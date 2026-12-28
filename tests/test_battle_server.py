"""Battle server (arcane_server.battle_server) with a fake engine: registration, the client protocol
(rc: control messages, player messages, update frames), ready handshake, results, forfeit, reconnect."""

from __future__ import annotations

import asyncio
import base64
import functools
import struct
from pathlib import Path

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError, web

from arcane_server import battle_script, remote_battles, smart_ai
from arcane_server.battle_server import battle as battle_mod
from arcane_server.battle_server import seeding
from arcane_server.battle_server.battle import parse_control
from arcane_server.battle_server.engine import EngineCommand
from arcane_server.battle_server.server import SERVER, BattleServerSettings, create_app
from arcane_server.config import AI_LEVELS, load_settings
from arcane_server.remote_battles import internal_headers
from arcane_server.proto import serverproto_pb2 as pb

SECRET = "s3cret"


class FakeEngine:
    """Engine stand-in: every update emits one result with the tick count; the battle ends at `end_after`
    ticks (team 0 wins) or on a forfeit (the other team wins)."""

    def __init__(self, end_after: int = 6) -> None:
        self.end_after = end_after
        self.calls: list[tuple] = []
        self.ticks = 0
        self.ended = False
        self.forfeit_by: int | None = None
        self.messages: list[tuple[int, bytes]] = []
        self.dt_total = 0.0
        self.catch_up_at: int | None = None  # the tick the last catch-up buffer was taken at
        self.slow_catch_up = 0  # ticks' worth of time a catch-up takes (other work may run meanwhile)
        self.script = b""

    async def start(self, script: bytes) -> None:
        self.script = script
        self.calls.append(("start", len(script)))

    async def init(self) -> int:
        return 0

    async def bootstrap(self, battle: int, bootstrap: bytes, debug: bool = False) -> None:
        self.bootstrapped = pb.BattleLib_Bootstrap.FromString(bootstrap)
        self.calls.append(("bootstrap",))

    async def begin(self, battle: int) -> None:
        self.calls.append(("begin",))

    async def message(self, battle: int, player: int, msg: bytes) -> None:
        self.messages.append((player, msg))

    async def forfeit(self, battle: int, player: int) -> None:
        self.forfeit_by = player

    async def update(self, battle: int, dt: float, unscaled_dt: float, now: int, flags: int = 0) -> bytes:
        if self.ended:
            return b""
        self.ticks += 1
        self.dt_total += dt
        r = pb.BattleLib_UpdateResult(clock_s=float(self.ticks))
        if self.forfeit_by is not None or self.ticks >= self.end_after:
            self.ended = True
            r.battle_ended.winning_team = 1 - self.forfeit_by if self.forfeit_by is not None else 0
            r.battle_ended.reason = 4 if self.forfeit_by is not None else 1
            r.battle_ended.team_results.add(team_id=0, star_count=2)
            r.battle_ended.team_results.add(team_id=1, star_count=0)
            r.battle_ended.unit_results.add(persistent_id=1, is_alive=True, health_percent=0.25)
            r.battle_ended.unit_results.add(persistent_id=7, is_alive=False, health_percent=0.0)
        return pb.BattleLib_UpdateResultList(results=[r]).SerializeToString()

    async def catch_up(self, battle: int) -> bytes:
        self.catch_up_at = self.ticks
        await asyncio.sleep(self.slow_catch_up * battle_mod.TICK_S)
        r = pb.BattleLib_UpdateResult(clock_s=-1.0)
        return pb.BattleLib_UpdateResultList(results=[r]).SerializeToString()

    async def close(self) -> None:
        self.calls.append(("close",))


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(battle_mod, "TICK_S", 0.01)
    monkeypatch.setattr(battle_mod, "END_LINGER_S", 0.2)


EN = 1661400315776363  # constants.autobattleDefaultAiPlayer: a PvP-kind defender's AI
LI, BOSS = 4356768517700546, 6901341996135235  # a PvE enemy AI (smart_ai.PVE_ENEMY_AIS), a raid boss's
SCRIPTS = {level: f"/*{level}*/" for level in AI_LEVELS}


def bootstrap(humans: int, ai: int = EN) -> pb.BattleLib_Bootstrap:
    """Players 0 and 1 (team = id): the first `humans` connect, the others the engine plays (`ai`)."""
    bs = pb.BattleLib_Bootstrap(ruleset=2)
    for pid in (0, 1):
        bs.players.add(player_id=pid, team_id=pid, is_human=True, enable_auto=pid >= humans,
                       ai_content_id=EN if pid < humans else ai)
    return bs


@pytest.fixture
async def bserver(aiohttp_client):
    reports: list[pb.MultiplayerBattleEndRequest] = []
    report_headers: list[dict[str, str]] = []
    game = web.Application()

    async def battle_end(request: web.Request) -> web.Response:
        assert internal_headers(SECRET).items() <= request.headers.items()
        reports.append(pb.MultiplayerBattleEndRequest.FromString(await request.read()))
        report_headers.append(dict(request.headers))
        return web.Response(text="ok")

    game.router.add_post("/internal/multiplayer_battle_end", battle_end)
    game_client = await aiohttp_client(game)
    settings = BattleServerSettings(host="127.0.0.1", port=0, secret=SECRET,
                                    game_url=str(game_client.make_url("")).rstrip("/"),
                                    engine=EngineCommand(("unused",)), gamedata_json=Path("unused"))
    app = create_app(settings, SCRIPTS, default_ai=EN)
    engines: list[FakeEngine] = []

    def factory() -> FakeEngine:
        engines.append(FakeEngine())
        return engines[-1]

    app[SERVER].engine_factory = factory
    client = await aiohttp_client(app)
    client.reports, client.engines, client.report_headers = reports, engines, report_headers
    return client


async def register(client, battle_id: str, humans: int, **kw) -> web.Response:
    players = [{"player_id": pid, "token": f"tok{pid}", "public_id": f"P{pid}"} for pid in range(humans)]
    body = {"battle_id": battle_id, "kind": "pvp", "report_token": "report",
            "bootstrap": base64.b64encode(bootstrap(humans).SerializeToString()).decode(), "players": players, **kw}
    return await client.post("/internal/battles", json=body, headers=internal_headers(SECRET))


async def receive_until_end(ws) -> tuple[list[str], list[pb.BattleLib_UpdateResult]]:
    texts, results = [], []
    while True:
        msg = await asyncio.wait_for(ws.receive(), 5)
        if msg.type == WSMsgType.TEXT:
            texts.append(msg.data)
        elif msg.type == WSMsgType.BINARY:
            results.extend(pb.BattleLib_UpdateResultList.FromString(msg.data).results)
            if results[-1].HasField("battle_ended"):
                return texts, results
        else:
            raise AssertionError(f"socket closed early: {msg}")


def test_control_messages():
    assert parse_control("rc:1") == (1, [])
    assert parse_control("rc:5:0:1.5:2") == (5, ["0", "1.5", "2"])
    assert parse_control("hello") is None and parse_control("rc:x") is None
    assert battle_mod.control(pb.BattleLib_Bootstrap.ALL_CLIENTS_READY) == "rc:3"


async def test_registration_needs_secret_and_matching_players(bserver):
    r = await bserver.post("/internal/battles", json={}, headers=internal_headers("wrong"))
    assert r.status == 403
    bad = await register(bserver, "b0", 1, players=[{"player_id": 7, "token": "t"}])
    assert bad.status == 400
    assert (await register(bserver, "b1", 1)).status == 200
    assert (await register(bserver, "b1", 1)).status == 409
    with pytest.raises(WSServerHandshakeError):
        await bserver.ws_connect("/?battle_id=b1&player_token=nope")  # wrong token


async def test_a_game_server_on_other_code_cannot_register(bserver):
    """Out-of-step deploys fail the battle's start (remote_battles.PROTOCOL), not its scoring."""
    ok = await register(bserver, "b1", 1)
    assert ok.status == 200 and ok.headers[remote_battles.PROTOCOL_HEADER] == str(remote_battles.PROTOCOL)
    body = {"battle_id": "b2", "kind": "pvp", "report_token": "r", "players": [],
            "bootstrap": base64.b64encode(bootstrap(0).SerializeToString()).decode()}
    for old in ({remote_battles.SECRET_HEADER: SECRET},  # protocol 1: no header
                {**internal_headers(SECRET), remote_battles.PROTOCOL_HEADER: str(remote_battles.PROTOCOL + 1)}):
        r = await bserver.post("/internal/battles", json=body, headers=old)
        assert r.status == 409 and "same release" in await r.text()
    assert "b2" not in bserver.app[SERVER].battles


async def test_the_game_server_refuses_a_battle_server_on_other_code(aiohttp_client, monkeypatch):
    """A battle server on older code answers the registration without remote_battles.PROTOCOL_HEADER."""
    async def registered(_request: web.Request) -> web.Response:
        return web.json_response({"state": "waiting"})

    old = web.Application()
    old.router.add_post("/internal/battles", registered)
    old_client = await aiohttp_client(old)
    monkeypatch.setenv("ARCANE_BATTLE_SERVER", "battle.test:1")
    monkeypatch.setenv("ARCANE_BATTLE_SECRET", SECRET)
    monkeypatch.setenv("ARCANE_BATTLE_SERVER_INTERNAL", str(old_client.make_url("")).rstrip("/"))
    settings = load_settings()
    assert settings.battle_server_internal == str(old_client.make_url("")).rstrip("/")
    with pytest.raises(remote_battles.BattleServerUnavailable, match="same release"):
        await remote_battles.register(settings, "b1", "pvp", b"", [], "report")


async def test_battle_against_the_engine_ai(bserver):
    """PvP/KOTH shape: one human (player 0), the defender is the engine's auto player."""
    assert (await register(bserver, "b1", 1)).status == 200
    ws = await bserver.ws_connect("/?battle_id=b1&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await ws.send_bytes(pb.BattleLib_PlayerMessage(auto_battle=pb.BattleLib_PlayerMessage.AutoBattle(enabled=True))
                        .SerializeToString())
    await ws.send_str("rc:5:0:2:1")
    texts, results = await receive_until_end(ws)
    assert "rc:5:0:2:1" in texts
    assert results[-1].clock_s == 6.0  # every update reached the client, the last one ends the battle
    assert results[-1].battle_ended.winning_team == 0
    engine = bserver.engines[0]
    assert [c[0] for c in engine.calls[:3]] == ["start", "bootstrap", "begin"]
    assert engine.messages and engine.messages[0][0] == 0
    # reported before the clients saw the end, with the server-only report token
    assert [(r.battle_id, r.winning_team_id, r.end_battle_auth_token) for r in bserver.reports] == [("b1", 0, "report")]
    assert (await asyncio.wait_for(ws.receive(), 5)).type in (WSMsgType.CLOSE, WSMsgType.CLOSED)
    await asyncio.sleep(0.05)
    assert "b1" not in bserver.app[SERVER].battles and ("close",) in engine.calls


async def test_battle_end_reports_the_engines_unit_results(bserver):
    """Every unit's end state (persistent id, alive, health) goes to the game server with the result: towers, raids,
    expeditions and club war keep the health of characters and bosses between battles."""
    assert (await register(bserver, "b10", 1)).status == 200
    ws = await bserver.ws_connect("/?battle_id=b10&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    units = remote_battles.decode_units(bserver.report_headers[-1][remote_battles.UNITS_HEADER])
    assert [(u.persistent_id, u.is_alive, u.health_percent) for u in units] == [(1, True, 0.25), (7, False, 0.0)]


async def test_battle_end_reports_the_engines_stars_and_the_survivors(bserver):
    """The result's MultiplayerBattleTeamResult.star_count is the engine's star rating per team (what the original
    battle server sent; the daily Arena Pack counts it), the surviving characters per team go in their own header."""
    assert (await register(bserver, "b11", 1)).status == 200
    ws = await bserver.ws_connect("/?battle_id=b11&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    report = bserver.reports[-1]
    assert [(t.team_id, t.star_count) for t in report.team_results] == [(0, 2), (1, 0)]
    assert remote_battles.decode_counts(bserver.report_headers[-1][remote_battles.SURVIVORS_HEADER]) is not None


async def test_two_humans_wait_for_each_other_and_forfeit(bserver):
    assert (await register(bserver, "b2", 2)).status == 200
    a = await bserver.ws_connect("/?battle_id=b2&player_token=tok0")
    b = await bserver.ws_connect("/?battle_id=b2&player_token=tok1")
    await a.send_str("rc:1")
    await asyncio.sleep(0.1)
    assert bserver.engines[0].ticks == 0  # waits for player 1
    await b.send_str("rc:1")
    assert (await asyncio.wait_for(a.receive(), 5)).data == "rc:3"
    assert (await asyncio.wait_for(b.receive(), 5)).data == "rc:3"
    await b.send_str("rc:4:1:123")  # emote: everyone gets it (the sender plays it on the echo)
    await b.send_str("rc:7:1")  # B quits
    for ws in (a, b):
        texts, results = await receive_until_end(ws)
        assert "rc:4:1:123" in texts
        assert results[-1].battle_ended.winning_team == 0 and results[-1].battle_ended.reason == 4
    assert [r.winning_team_id for r in bserver.reports] == [0]


async def test_reconnect_gets_catch_up(bserver, monkeypatch):
    bserver.engines.clear()
    assert (await register(bserver, "b3", 1)).status == 200
    bserver.engines[0].end_after = 60
    ws = await bserver.ws_connect("/?battle_id=b3&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await asyncio.wait_for(ws.receive(), 5)  # an update
    await ws.close()
    ws2 = await bserver.ws_connect("/?battle_id=b3&player_token=tok0")
    await ws2.send_str("rc:1")
    assert (await asyncio.wait_for(ws2.receive(), 5)).data == "rc:3"
    first = pb.BattleLib_UpdateResultList.FromString((await asyncio.wait_for(ws2.receive(), 5)).data)
    assert first.results[0].clock_s == -1.0  # the engine's catch-up buffer comes first
    _, results = await receive_until_end(ws2)
    assert results[-1].battle_ended.winning_team == 0


async def test_reconnect_gets_no_tick_before_its_catch_up(bserver):
    """A socket that reconnects mid-battle joins the tick broadcast only once rc:3 and the catch-up went out to it:
    ticks while it connects or while the catch-up is taken never come first (the client would take one for the
    catch-up), and the first tick after the catch-up is the one right after it (none lost, none twice)."""
    bserver.engines.clear()
    assert (await register(bserver, "b5", 1)).status == 200
    engine = bserver.engines[0]
    engine.end_after = 200
    ws = await bserver.ws_connect("/?battle_id=b5&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await asyncio.wait_for(ws.receive(), 5)  # an update
    ws2 = await bserver.ws_connect("/?battle_id=b5&player_token=tok0")  # a second tab / the reconnect
    await ws.close()
    while engine.ticks < 5:  # ticks run while the new socket has not asked for the catch-up yet
        await asyncio.sleep(battle_mod.TICK_S)
    engine.slow_catch_up = 3  # and while the catch-up is taken
    await ws2.send_str("rc:1")
    assert (await asyncio.wait_for(ws2.receive(), 5)).data == "rc:3"
    first = pb.BattleLib_UpdateResultList.FromString((await asyncio.wait_for(ws2.receive(), 5)).data)
    assert first.results[0].clock_s == -1.0  # the catch-up comes right after rc:3
    nxt = pb.BattleLib_UpdateResultList.FromString((await asyncio.wait_for(ws2.receive(), 5)).data)
    assert nxt.results[0].clock_s == engine.catch_up_at + 1


async def test_speed_scales_battle_time(bserver):
    assert (await register(bserver, "b4", 1)).status == 200
    engine = bserver.engines[-1]
    engine.end_after = 20
    ws = await bserver.ws_connect("/?battle_id=b4&player_token=tok0")
    await ws.send_str("rc:5:0:3,0:2")  # a client in a comma-decimal locale
    await ws.send_str("rc:1")
    await receive_until_end(ws)
    battle_time = engine.dt_total
    assert battle_time > 20 * battle_mod.TICK_S * 2  # ~3x real time


async def _texts_until_ready(ws) -> list[str]:
    """The control messages up to and including rc:3 (the battle starts, or a rejoin's catch-up follows)."""
    texts = []
    while not texts or texts[-1] != "rc:3":
        texts.append((await asyncio.wait_for(ws.receive(), 5)).data)
    return texts


async def test_the_engine_played_side_is_shown_at_the_battles_speed(bserver):
    """The client plays each turn at the speed told for the player whose turn it is (1x for one never told), while the
    engine runs the whole battle at the humans' speed: untold, the computer's turns played at 1x fell behind the
    engine, and the human's own turn was shown when most of its time was gone (its basic attack then went off by itself)."""
    assert (await register(bserver, "sp1", 1)).status == 200
    bserver.engines[-1].end_after = 30
    ws = await bserver.ws_connect("/?battle_id=sp1&player_token=tok0")
    await ws.send_str("rc:5:0:1.5:1")  # before the battle starts: the speed the player last used
    await ws.send_str("rc:1")
    before = await _texts_until_ready(ws)
    assert "rc:5:0:1.5:1" in before and "rc:5:1:1.5:1" in before
    await ws.send_str("rc:5:0:2:2")
    texts, _ = await receive_until_end(ws)
    assert texts == ["rc:5:0:2:2", "rc:5:1:2:2"]


async def test_a_client_that_joins_late_is_told_every_speed(bserver):
    """A speed told before a client connected (the opponent's, at a two-human start; every one, after a reconnect)."""
    assert (await register(bserver, "sp2", 2)).status == 200
    engine = bserver.engines[-1]
    engine.end_after = 500
    one = await bserver.ws_connect("/?battle_id=sp2&player_token=tok0")
    await one.send_str("rc:5:0:2:2")
    assert (await asyncio.wait_for(one.receive(), 5)).data == "rc:5:0:2:2"
    two = await bserver.ws_connect("/?battle_id=sp2&player_token=tok1")
    await one.send_str("rc:1")
    await two.send_str("rc:1")
    assert "rc:5:0:2:2" in await _texts_until_ready(two)
    await two.close()
    again = await bserver.ws_connect("/?battle_id=sp2&player_token=tok1")
    await again.send_str("rc:1")
    assert "rc:5:0:2:2" in await _texts_until_ready(again)
    engine.end_after = 0


async def test_a_player_who_left_is_shown_at_the_speed_of_those_still_there(bserver):
    """The engine runs at the slowest connected human's speed: once the slower one is gone, their turns too."""
    assert (await register(bserver, "sp3", 2)).status == 200
    engine = bserver.engines[-1]
    engine.end_after = 60
    socks = [await bserver.ws_connect(f"/?battle_id=sp3&player_token=tok{i}") for i in (0, 1)]
    await socks[0].send_str("rc:5:0:2:2")
    await socks[1].send_str("rc:5:1:1:0")
    for ws in socks:
        await ws.send_str("rc:1")
    await _texts_until_ready(socks[0])
    await socks[1].close()
    texts, _ = await receive_until_end(socks[0])
    assert "rc:5:1:2:2" in texts


def test_helper_protocol_framing():
    """The request framing cas_jit expects (native/cas_jit/src/protocol.h) (little endian: u32 length incl. op byte, op, payload)."""
    from arcane_server.battle_server import engine

    payload = struct.pack("<iffiq", 3, 0.05, 0.05, 0, 1700000000)
    frame = struct.pack("<IB", len(payload) + 1, engine.OP_UPDATE) + payload
    assert len(frame) == 4 + 1 + 24 and frame[4] == 8


def test_battle_end_carries_the_humans_activity_trackers():
    """Leaderboard contest trackers (PvP damage contests) go back to the game server per human, by public id."""
    ended = pb.BattleLib_UpdateResult.BattleEnded(winning_team=0)
    ended.player_results.add(player_id=0).activity_trackers.add(activity_id=11, tracker_id=6290676694293718, value=23456)
    ended.player_results.add(player_id=1).activity_trackers.add(activity_id=12, tracker_id=1, value=5)  # not a human
    humans = {0: battle_mod.Human(0, "tok", "pub-0")}
    assert battle_mod.activities(humans, ended) == (("pub-0", 11, 6290676694293718, 23456),)


def test_engine_command_keeps_windows_paths():
    """ARCANE_ENGINE_CMD on Windows: backslashes stay (a POSIX split dropped them, so the helper was not found)."""
    from arcane_server.battle_server.engine import split_command

    assert split_command(r'"C:\a b\cas_jit.exe" C:\x\libcas.so 64', windows=True) == (
        r"C:\a b\cas_jit.exe", r"C:\x\libcas.so", "64")
    assert split_command("'/a b/cas_jit' /x/libcas.so", windows=False) == ("/a b/cas_jit", "/x/libcas.so")


async def test_an_unknown_ai_level_is_refused(bserver):
    assert (await register(bserver, "u1", 1, ai_level="hard")).status == 400


async def _engine_of(bserver) -> FakeEngine:
    for _ in range(100):  # the battle bootstraps in the background
        if bserver.engines and ("bootstrap",) in bserver.engines[-1].calls:
            return bserver.engines[-1]
        await asyncio.sleep(0.01)
    raise AssertionError("the battle never bootstrapped")


async def _register_at(bserver, battle_id: str, bs: pb.BattleLib_Bootstrap, level: str, humans: int = 1):
    players = [{"player_id": pid, "token": f"tok{pid}", "public_id": f"P{pid}"} for pid in range(humans)]
    body = {"battle_id": battle_id, "kind": "pvp", "report_token": "report", "ai_level": level, "players": players,
            "bootstrap": base64.b64encode(bs.SerializeToString()).decode()}
    return await bserver.post("/internal/battles", json=body, headers=internal_headers(SECRET))


def _script(engine: FakeEngine) -> str:
    return battle_script.decode(engine.script)


@pytest.mark.parametrize("level", AI_LEVELS)
async def test_a_pvp_defender_plays_at_the_ai_level(bserver, level):
    """A PvP-kind defender (the default AI, En) plays the level's script (insearch.level_scripts): original the
    engine's own AI; above it ImitAi (its AI id), which at mid / high searches inside the engine. The human's own AI is
    never changed."""
    assert (await _register_at(bserver, f"d-{level}", bootstrap(1), level)).status == 200
    engine = await _engine_of(bserver)
    assert _script(engine).endswith(f"/*{level}*/")
    assert [p.ai_content_id for p in engine.bootstrapped.players] == [EN, EN if level == "original" else smart_ai.IMIT_AI_ID]


@pytest.mark.parametrize("level", AI_LEVELS)
async def test_a_pve_enemy_plays_the_levels_script(bserver, level):
    """A PvE enemy (li, a browser's battle) keeps its AI id: the level's script makes it ImitAi (with the search at
    mid / high), as a client's served script does."""
    assert (await _register_at(bserver, f"e-{level}", bootstrap(1, ai=LI), level)).status == 200
    engine = await _engine_of(bserver)
    assert _script(engine).endswith(f"/*{level}*/")
    assert [p.ai_content_id for p in engine.bootstrapped.players] == [EN, LI]


@pytest.mark.parametrize("level", ["ml", "high"])
async def test_a_boss_and_a_human_on_auto_are_left_as_they_are(bserver, level):
    """A raid boss's AI stays (the level's script leaves it alone); a human on auto plays as its own AUTO."""
    assert (await _register_at(bserver, f"b1-{level}", bootstrap(1, ai=BOSS), level)).status == 200
    assert [p.ai_content_id for p in (await _engine_of(bserver)).bootstrapped.players] == [EN, BOSS]
    both = bootstrap(2)
    both.players[0].enable_auto = True
    assert (await _register_at(bserver, f"b2-{level}", both, level, humans=2)).status == 200
    assert [p.ai_content_id for p in (await _engine_of(bserver)).bootstrapped.players] == [EN, EN]


def test_every_level_needs_a_script():
    settings = BattleServerSettings(host="127.0.0.1", port=0, secret=SECRET, game_url="http://unused",
                                    engine=EngineCommand(("unused",)), gamedata_json=Path("unused"))
    with pytest.raises(ValueError, match="not every AI level"):
        create_app(settings, {"original": ""})


async def test_a_battle_is_seeded_by_its_id_under_the_servers_secret(bserver):
    """The same battle id gets the same seeded script; another id another seed (seeding.py: Math.random and the sort
    pivots), so a battle plays the same on every host. The seed is keyed by the server's secret: a client knows its
    battle's id, and must not be able to compute the dice from it."""
    scripts = []
    for battle_id in ("s1", "s2"):
        assert (await register(bserver, battle_id, 1)).status == 200
        scripts.append(_script(await _engine_of(bserver)))
    one, two = scripts
    assert one == seeding.seeded_js("/*original*/", seeding.battle_seed("s1", SECRET))
    assert two == seeding.seeded_js("/*original*/", seeding.battle_seed("s2", SECRET)) and one != two
    assert seeding.battle_seed("s1", SECRET) != seeding.battle_seed("s1", "another secret")


def test_a_seeded_script_stays_strict():
    """The battle script starts with "use strict": the seeding goes after it, or the whole script would run sloppy
    (an undeclared assignment making a global instead of failing, as it does in the original)."""
    js = seeding.seeded_js('"use strict";var a=1;', 7)
    assert js.startswith('"use strict";var G=') and js.endswith("var a=1;") and "G.__battleSeed=7;" in js
    assert seeding.seeded_js("var a=1;", 7).startswith("var G=")


class VirtualClock:
    """A battle's clock, sleep and wall clock on virtual time (a tick's sleep advances it at once)."""

    def __init__(self) -> None:
        self.t = 0.0

    def clock(self) -> float:
        return self.t

    def wall(self) -> float:
        return 1_700_000_000 + self.t

    async def sleep(self, s: float) -> None:
        self.t += s
        await asyncio.sleep(0)


class SearchingEngine(FakeEngine):
    """At tick 2 an AI decided inside the update: the search's SEARCH line says it took 300 ms, and it did."""

    def __init__(self, clock: VirtualClock) -> None:
        super().__init__(end_after=6)
        self.clock = clock
        self.dts: list[float] = []

    async def update(self, battle: int, dt: float, unscaled_dt: float, now: int, flags: int = 0) -> bytes:
        self.dts.append(unscaled_dt)
        lst = pb.BattleLib_UpdateResultList.FromString(await super().update(battle, dt, unscaled_dt, now, flags))
        if self.ticks == 2:
            lst.results[0].debug_logs.append("SEARCH 1 300 4 0 3")
            self.clock.t += 0.3
        return lst.SerializeToString()


async def test_an_ai_deciding_inside_the_engine_takes_no_game_time(bserver):
    """The update after a search does not hand the search's time to the engine as game time (the unit after the
    decision would lose that much of its turn; an AI's decision takes no game time in the original)."""
    vt = VirtualClock()
    engines: list[SearchingEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(SearchingEngine(vt)) or engines[-1]
    bserver.app[SERVER].battle_factory = functools.partial(battle_mod.Battle, clock=vt.clock, sleep=vt.sleep,
                                                           wall=vt.wall)
    assert (await register(bserver, "t1", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=t1&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert engines[0].dts[2] == pytest.approx(battle_mod.TICK_S)  # not 0.3 more
    assert all(dt >= 0 for dt in engines[0].dts)
    assert battle_mod.search_seconds(b"") == 0.0
