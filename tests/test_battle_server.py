"""Battle server (arcane_server.battle_server) with a fake engine: registration, the client protocol
(rc: control messages, player messages, update frames), ready handshake, results, forfeit, reconnect."""

from __future__ import annotations

import asyncio
import base64
import json
import struct
from pathlib import Path

import pytest
from aiohttp import WSMsgType, WSServerHandshakeError, web

from arcane_server import remote_battles, smart_ai
from arcane_server.battle_server import lookahead as lookahead_mod
from arcane_server.battle_server import battle as battle_mod
from arcane_server.battle_server.battle import parse_control
from arcane_server.battle_server.engine import EngineCommand
from arcane_server.battle_server.server import SECRET_HEADER, SERVER, BattleServerSettings, create_app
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

    async def start(self, script: bytes) -> None:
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
LEVEL_SCRIPTS = {"ml": b"ml script", "mid": b"mid script", "high": b"high script"}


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
        assert request.headers[SECRET_HEADER] == SECRET
        reports.append(pb.MultiplayerBattleEndRequest.FromString(await request.read()))
        report_headers.append(dict(request.headers))
        return web.Response(text="ok")

    game.router.add_post("/internal/multiplayer_battle_end", battle_end)
    game_client = await aiohttp_client(game)
    settings = BattleServerSettings(host="127.0.0.1", port=0, secret=SECRET,
                                    game_url=str(game_client.make_url("")).rstrip("/"),
                                    engine=EngineCommand(("unused",)), gamedata_json=Path("unused"))
    app = create_app(settings, b"script", LEVEL_SCRIPTS, default_ai=EN)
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
    return await client.post("/internal/battles", json=body, headers={SECRET_HEADER: SECRET})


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
    r = await bserver.post("/internal/battles", json={}, headers={SECRET_HEADER: "wrong"})
    assert r.status == 403
    bad = await register(bserver, "b0", 1, players=[{"player_id": 7, "token": "t"}])
    assert bad.status == 400
    assert (await register(bserver, "b1", 1)).status == 200
    assert (await register(bserver, "b1", 1)).status == 409
    with pytest.raises(WSServerHandshakeError):
        await bserver.ws_connect("/?battle_id=b1&player_token=nope")  # wrong token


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


async def test_battle_end_reports_the_engines_star_count(bserver):
    """The engine's own star count per team goes to the game server with the result (PvE stars)."""
    assert (await register(bserver, "b9", 1)).status == 200
    ws = await bserver.ws_connect("/?battle_id=b9&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert bserver.report_headers[-1][remote_battles.STARS_HEADER] == "2,0"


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


class TurnEngine(FakeEngine):
    """A FakeEngine whose updates carry what the planned battle's script logs (lookahead.engine_script): the
    entry calls (LA) and the units' turn starts (LT, each twice, as Extern_UnitTurnStart fires)."""

    TURNS = {2: (6, 1), 3: (1, 0), 4: (7, 1)}  # tick -> (unit, team)

    def __init__(self) -> None:
        super().__init__(end_after=6)
        self.bootstrap_bytes = b""
        self.script = b""

    async def start(self, script: bytes) -> None:
        self.script = script
        await super().start(script)

    async def bootstrap(self, battle: int, bootstrap: bytes, debug: bool = False) -> None:
        self.bootstrap_bytes = bootstrap
        await super().bootstrap(battle, bootstrap, debug)

    def lines(self, tick: int) -> list[str]:
        """The script's records in this tick's update: a turn begins in Battle_TryBeginNextTurn and fires twice."""
        if tick not in self.TURNS:
            return []
        unit, team = self.TURNS[tick]
        return [next_turn_record(), turn_start(unit, team), turn_start(unit, team)]

    async def update(self, battle: int, dt: float, unscaled_dt: float, now: int, flags: int = 0) -> bytes:
        lst = pb.BattleLib_UpdateResultList.FromString(await super().update(battle, dt, unscaled_dt, now, flags))
        lines = self.lines(self.ticks)
        if lines and lst.results:
            lst.results[0].debug_logs.extend([*lines, "a line the clients keep"])
        return lst.SerializeToString()


def next_turn_record() -> str:
    """The recorder's line for the native side's Battle_TryBeginNextTurn(0, true, false) (where a new turn begins)."""
    return "LA " + json.dumps([lookahead_mod.BINDINGS["entries"]["Battle_TryBeginNextTurn"], [0, 1, 0]])


def spell_record(player: int, spell: int) -> str:
    """The recorder's line for a player's spell cast (Battle_UseAbility_V2, source type 2)."""
    return "LA " + json.dumps([lookahead_mod.BINDINGS["entries"]["Battle_UseAbility_V2"], [player, 2, player, 0, spell, 0]])


def turn_start(unit: int, team: int, bz: int = 12) -> str:
    """The recorder's line for Extern_UnitTurnStart: the script's {l: unit, bz: turn seconds, ab: team}."""
    return "LT " + json.dumps({"l": unit, "bz": bz, "ab": team})


class FakePlanner:
    def __init__(self, script: bytes) -> None:
        self.plans: list[tuple] = []

    def plan(self, calls, seed, player, team, players):
        self.plans.append((len(calls), player, team, tuple(players)))
        return {"unit": {1: 6, 2: 7}[len(self.plans)], "options": [{"ability": 2, "target": 3}], "best": 0}

    def close(self) -> None:
        self.closed = True


async def test_lookahead_plays_the_planned_defender(bserver, monkeypatch):
    """lookahead_defender: the engine-played player becomes manual, its units' casts come from the planner at their
    turn start (once per turn, not for the other team), and the clients never see the script's records."""
    from arcane_server.battle_server import lookahead

    monkeypatch.setattr(lookahead, "engine_script", lambda script, seed: b"recording:" + script)
    planners: list[FakePlanner] = []
    bserver.app[SERVER].planner_factory = lambda script, peek: planners.append(FakePlanner(script)) or planners[-1]
    engines: list[TurnEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(TurnEngine()) or engines[-1]
    assert (await register(bserver, "p1", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p1&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    _, results = await receive_until_end(ws)
    engine = engines[0]
    assert engine.script == b"recording:script"
    assert [p.enable_auto for p in pb.BattleLib_Bootstrap.FromString(engine.bootstrap_bytes).players] == [False, False]
    # one plan per planned turn (units 6 and 7 of team 1), with the calls recorded so far
    assert [(n, player, team) for n, player, team, _ in planners[0].plans] == [(1, 1, 1), (3, 1, 1)]
    casts = [(pid, pb.BattleLib_PlayerMessage.FromString(m).casts[0]) for pid, m in engine.messages]
    assert [(pid, c.source_type, c.source_id, c.ability_id, c.target_unit) for pid, c in casts] == \
        [(1, 1, 6, 2, 3), (1, 1, 7, 2, 3)]
    logs = [line for r in results for line in r.debug_logs]
    assert logs.count("a line the clients keep") == 3 and not any(line.startswith(("LA ", "LT ")) for line in logs)


class ScriptedTurnEngine(TurnEngine):
    """Each tick's script records as given (LINES: tick -> lines)."""

    LINES: dict[int, list[str]] = {}

    def lines(self, tick: int) -> list[str]:
        return self.LINES.get(tick, [])


class Unit6Planner(FakePlanner):
    def plan(self, calls, seed, player, team, players):
        self.plans.append((len(calls), player, team, tuple(players)))
        return {"unit": 6, "options": [{"ability": 2, "target": 3}], "best": 0}


@pytest.mark.parametrize("lines, plans", [
    # one turn whose two fires differ: the second carries the time its turn-start effects took (ceil(12 + 2.2))
    ({2: [next_turn_record(), turn_start(6, 1, 12), turn_start(6, 1, 15)]}, 1),
    # the player's spell keeps the unit's turn: the script fires its start again, with a fresh duration
    ({2: [next_turn_record(), turn_start(6, 1), turn_start(6, 1)], 3: [spell_record(1, 9), turn_start(6, 1, 20)]}, 1),
    # unit 7 dies at its turn start (a damage-over-time effect) and unit 6's turn begins in the same call
    ({2: [next_turn_record(), turn_start(7, 1), turn_start(7, 1), turn_start(6, 1), turn_start(6, 1)]}, 1),
    # two turns of the same unit in a row (an extra turn), the same payloads: each is planned
    ({2: [next_turn_record(), turn_start(6, 1), turn_start(6, 1)],
      4: [next_turn_record(), turn_start(6, 1), turn_start(6, 1)]}, 2),
], ids=["fires-differ", "spell-refire", "chained-start", "extra-turn"])
async def test_each_turn_is_planned_once(bserver, monkeypatch, caplog, lines, plans):
    """A turn begins only in Battle_TryBeginNextTurn (the script's tl(), when no unit is acting): its starts there are
    one turn, planned once for the unit acting after the update; a start fired in another entry (the player's spell
    keeps the turn) is the same turn. The engine refused the second cast when one turn was planned twice."""
    monkeypatch.setattr(lookahead_mod, "engine_script", lambda script, seed: b"recording:" + script)
    planners: list[Unit6Planner] = []
    bserver.app[SERVER].planner_factory = lambda script, peek: planners.append(Unit6Planner(script)) or planners[-1]
    engines: list[ScriptedTurnEngine] = []
    engine_cls = type("Engine", (ScriptedTurnEngine,), {"LINES": lines})
    bserver.app[SERVER].engine_factory = lambda: engines.append(engine_cls()) or engines[-1]
    assert (await register(bserver, "p9", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p9&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert len(planners[0].plans) == plans
    assert [pb.BattleLib_PlayerMessage.FromString(m).casts[0].source_id for _, m in engines[0].messages] == [6] * plans
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "no plan" in r.getMessage()]


class SummonTurnEngine(TurnEngine):
    """Unit 11, a summon on the planned team, takes turns at ticks 2 and 4 around unit 6's."""

    TURNS = {2: (11, 1), 3: (6, 1), 4: (11, 1)}


class OwnersPlanner(FakePlanner):
    """Unit 11 is not the player's (its owner is another): the planner says so, as js/lookahead.js does."""

    def plan(self, calls, seed, player, team, players):
        self.plans.append((len(calls), player, team, tuple(players)))
        if len(self.plans) != 2:
            return {"none": lookahead_mod.NOT_OURS}
        return {"unit": 6, "options": [{"ability": 2, "target": 3}], "best": 0}


async def test_a_unit_the_player_does_not_own_is_left_to_the_engine(bserver, monkeypatch, caplog):
    """A turn start on the planned team for a unit its player does not play (a summon, owner F5 another): the planner
    says so, the server sends no cast and logs no warning, and asks again on its next turn (unit ids are reused)."""
    monkeypatch.setattr(lookahead_mod, "engine_script", lambda script, seed: b"recording:" + script)
    planners: list[OwnersPlanner] = []
    bserver.app[SERVER].planner_factory = lambda script, peek: planners.append(OwnersPlanner(script)) or planners[-1]
    engines: list[SummonTurnEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(SummonTurnEngine()) or engines[-1]
    assert (await register(bserver, "p4", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p4&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert len(planners[0].plans) == 3  # unit 11 at ticks 2 and 4, unit 6 at tick 3
    casts = [pb.BattleLib_PlayerMessage.FromString(m).casts[0].source_id for _, m in engines[0].messages]
    assert casts == [6]
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "no plan" in r.getMessage()]


class NoOptionPlanner(FakePlanner):
    """Unit 6 has no option on its first turn (stunned, say), then has one."""

    def plan(self, calls, seed, player, team, players):
        self.plans.append((len(calls), player, team, tuple(players)))
        if len(self.plans) == 1:
            return {"none": lookahead_mod.NO_OPTION}
        return {"unit": 6, "options": [{"ability": 2, "target": 3}], "best": 0}


class SameUnitTwiceEngine(TurnEngine):
    TURNS = {2: (6, 1), 3: (1, 0), 4: (6, 1)}


async def test_a_turn_with_no_option_is_left_to_the_engine(bserver, monkeypatch, caplog):
    """No option this turn: no cast and no warning; the unit is planned again on its next turn."""
    monkeypatch.setattr(lookahead_mod, "engine_script", lambda script, seed: b"recording:" + script)
    planners: list[NoOptionPlanner] = []
    bserver.app[SERVER].planner_factory = lambda script, peek: planners.append(NoOptionPlanner(script)) or planners[-1]
    engines: list[SameUnitTwiceEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(SameUnitTwiceEngine()) or engines[-1]
    assert (await register(bserver, "p5", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p5&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert len(planners[0].plans) == 2
    assert [pb.BattleLib_PlayerMessage.FromString(m).casts[0].source_id for _, m in engines[0].messages] == [6]
    assert not [r for r in caplog.records if r.levelname == "WARNING" and "no plan" in r.getMessage()]


class SpellPlanner(FakePlanner):
    """Unit 6's turn: a spell first (ability 9 on unit 2), then the unit's cast."""

    def plan(self, calls, seed, player, team, players):
        self.plans.append((len(calls), player, team, tuple(players)))
        return {"spell": {"ability": 9, "target": 2}, "unit": 6, "options": [{"ability": 2, "target": 3}], "best": 0}


class OneTurnEngine(TurnEngine):
    TURNS = {2: (6, 1)}


async def test_a_planned_spell_is_sent_before_the_units_cast(bserver, monkeypatch):
    """A manual player gets no spells from the engine: the planner's spell (source type 2, the player as caster) goes
    out before the unit's cast, which ends the turn."""
    monkeypatch.setattr(lookahead_mod, "engine_script", lambda script, seed: b"recording:" + script)
    bserver.app[SERVER].planner_factory = lambda script, peek: SpellPlanner(script)
    engines: list[OneTurnEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(OneTurnEngine()) or engines[-1]
    assert (await register(bserver, "p6", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p6&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    casts = [(pid, pb.BattleLib_PlayerMessage.FromString(m).casts[0]) for pid, m in engines[0].messages]
    assert [(pid, c.source_type, c.source_id, c.ability_id, c.target_unit) for pid, c in casts] == \
        [(1, 2, 1, 9, 2), (1, 1, 6, 2, 3)]


class DtEngine(TurnEngine):
    def __init__(self) -> None:
        super().__init__()
        self.dts: list[float] = []

    async def update(self, battle: int, dt: float, unscaled_dt: float, now: int, flags: int = 0) -> bytes:
        self.dts.append(dt)
        return await super().update(battle, dt, unscaled_dt, now, flags)


class SlowPlanner(FakePlanner):
    def plan(self, calls, seed, player, team, players):
        import time

        time.sleep(0.5)
        return super().plan(calls, seed, player, team, players)


async def test_thinking_time_is_not_game_time(bserver, monkeypatch):
    """The engine does not run while the planner decides, and the next update does not hand it that time as game
    time either (it would run the unit's turn timer out: the cast then arrives after the turn and is refused)."""
    monkeypatch.setattr(lookahead_mod, "engine_script", lambda script, seed: b"recording:" + script)
    bserver.app[SERVER].planner_factory = lambda script, peek: SlowPlanner(script)
    engines: list[DtEngine] = []
    bserver.app[SERVER].engine_factory = lambda: engines.append(DtEngine()) or engines[-1]
    assert (await register(bserver, "p7", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p7&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert len(engines[0].messages) == 2  # two plans of 0.5 s each
    assert max(engines[0].dts) < 0.25, engines[0].dts


async def test_a_planner_that_fails_to_start_is_an_error_not_a_missing_extra(bserver, caplog):
    """Only a missing `lookahead` extra (ImportError) is the quiet fallback to the engine's AI; any other failure to
    start the planner is logged as an error (a broken planner once passed for a missing extra)."""
    def broken(script: bytes, peek: bool):
        raise TypeError("unhashable type: 'dict'")

    bserver.app[SERVER].planner_factory = broken
    assert (await register(bserver, "p8", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p8&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    await receive_until_end(ws)
    assert [r.levelname for r in caplog.records if "planner failed to start" in r.getMessage()] == ["ERROR"]


def test_the_planner_starts_with_a_rollout_model():
    """Planner(rollout=..., halving=True) builds its script (it once failed on the model dict as a cache key)."""
    pytest.importorskip("py_mini_racer")
    from arcane_server import battle_script
    from arcane_server.config import load_settings
    from arcane_server.gamedata import Gamedata

    s = load_settings()
    if not s.gamedata_json.exists():
        pytest.skip("needs the content set")
    fixed = battle_script.fixed_script(bytes(Gamedata(s.gamedata_json).raw["battleScript"]))
    n = 34  # imitate.py's linear export (smart_ai.imit_pick_js): mean / std / w per option feature, bias, no ids
    model = {"mean": [0.0] * n, "std": [1.0] * n, "hidden": 0, "w": [0.0] * n, "b": [0.0], "ids": {}}
    p = lookahead_mod.Planner(fixed, rollout=model, halving=True)
    p.close()


def test_the_planners_answers_are_the_servers():
    """Every {none: reason} js/lookahead.js returns is one the server knows (lookahead.NOT_OURS / NO_OPTION)."""
    import re

    js = (Path(lookahead_mod.__file__).parent / "js" / "lookahead.js").read_text(encoding="utf-8")
    assert set(re.findall(r'none: "([^"]+)"', js)) == {lookahead_mod.NOT_OURS, lookahead_mod.NO_OPTION}


async def test_without_a_planner_the_engine_plays_the_defender(bserver, monkeypatch):
    """No planner on this battle server (the `lookahead` extra missing): the battle runs with the engine's AI."""
    def no_planner(script: bytes):
        raise ImportError("py_mini_racer")

    bserver.app[SERVER].planner_factory = no_planner
    assert (await register(bserver, "p2", 1, ai_level="mid")).status == 200
    ws = await bserver.ws_connect("/?battle_id=p2&player_token=tok0")
    await ws.send_str("rc:1")
    assert (await asyncio.wait_for(ws.receive(), 5)).data == "rc:3"
    _, results = await receive_until_end(ws)
    assert results[-1].battle_ended.winning_team == 0
    assert bserver.engines[0].calls[0] == ("start", len(b"script"))  # the plain script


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
    return await bserver.post("/internal/battles", json=body, headers={SECRET_HEADER: SECRET})


@pytest.mark.parametrize("level", ["original", "ml", "mid", "high"])
async def test_a_pvp_defender_plays_at_the_ai_level(bserver, level):
    """A PvP-kind defender (the default AI, En): original the engine's own AI on the fixed script; ml ImitAi (its AI
    id) on the ml script; mid / high planned by the lookahead on the fixed script (high's tries peek)."""
    peeks = []
    bserver.app[SERVER].planner_factory = lambda script, peek: peeks.append(peek) or FakePlanner(script)
    assert (await _register_at(bserver, f"d-{level}", bootstrap(1), level)).status == 200
    engine = await _engine_of(bserver)
    if level in ("mid", "high"):
        assert peeks == [level == "high"]
        return
    assert peeks == []
    assert engine.calls[0] == ("start", len(LEVEL_SCRIPTS["ml"] if level == "ml" else b"script"))
    assert [p.ai_content_id for p in engine.bootstrapped.players] == [EN, smart_ai.IMIT_AI_ID if level == "ml" else EN]


@pytest.mark.parametrize("level", ["ml", "mid", "high"])
async def test_a_pve_enemy_plays_the_levels_script(bserver, level):
    """A PvE enemy (li, a browser's battle) keeps its AI id: the level's script makes it ImitAi (with the search at
    mid / high), as a client's served script does; never planned."""
    peeks = []
    bserver.app[SERVER].planner_factory = lambda script, peek: peeks.append(peek) or FakePlanner(script)
    assert (await _register_at(bserver, f"e-{level}", bootstrap(1, ai=LI), level)).status == 200
    engine = await _engine_of(bserver)
    assert engine.calls[0] == ("start", len(LEVEL_SCRIPTS[level]))
    assert [p.ai_content_id for p in engine.bootstrapped.players] == [EN, LI] and peeks == []


async def test_a_boss_and_a_human_on_auto_are_left_as_they_are(bserver):
    """A raid boss's AI stays (the level's script leaves it alone); a human on auto plays as its own AUTO."""
    assert (await _register_at(bserver, "b1", bootstrap(1, ai=BOSS), "ml")).status == 200
    assert [p.ai_content_id for p in (await _engine_of(bserver)).bootstrapped.players] == [EN, BOSS]
    both = bootstrap(2)
    both.players[0].enable_auto = True
    assert (await _register_at(bserver, "b2", both, "ml", humans=2)).status == 200
    assert [p.ai_content_id for p in (await _engine_of(bserver)).bootstrapped.players] == [EN, EN]


async def test_a_level_without_its_script_is_refused(bserver):
    bserver.app[SERVER].level_scripts.pop("ml")
    assert (await _register_at(bserver, "n1", bootstrap(1), "ml")).status == 503
