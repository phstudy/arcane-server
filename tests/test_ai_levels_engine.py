"""The AI levels in the original engine, through the battle server (the way a PvP battle and a browser's PvE battle
are played), on virtual time: a PvP defender plays ImitAi searching inside the script at mid and high, the battle ends
and is reported, and the same battle id plays the same battle again (seeding.py); a PvE enemy plays the level's
script, which searches its decisions with a team health it trusts, its tries going on with the real dice only at
high.

Needs the battle host (cas_jit and the engine library) and the client content set; skipped where one is missing."""

from __future__ import annotations

import asyncio
import base64
import functools

import pytest
from aiohttp import WSMsgType, web

from arcane_server import battle_bootstrap as bb
from arcane_server import opponents, smart_ai
from arcane_server.battle_server import battle as battle_mod
from arcane_server.battle_server import insearch
from arcane_server.battle_server.engine import EngineCommand
from arcane_server.battle_server.server import SERVER, BattleServerSettings, create_app
from arcane_server.remote_battles import internal_headers
from arcane_server.battle_bootstrap import player_spell, player_unit
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import campaign, pvp
from arcane_server.proto import serverproto_pb2 as pb

from conftest import client_data_missing

SECRET = "s3cret"
EN = 1661400315776363
LI = 4356768517700546
PM = pb.BattleLib_PlayerMessage


def _ready() -> bool:
    s = load_settings()
    return not client_data_missing() and not EngineCommand.from_setting(s.engine_cmd).problems()


pytestmark = pytest.mark.skipif(not _ready(), reason="needs the battle host and the client content set")


class VirtualTime:
    """The battle's clock, sleep and wall clock on virtual time: a tick's sleep advances the clock at once, so the
    battle runs as fast as the engine does (a test waits for no game time)."""

    def __init__(self) -> None:
        self.t = 0.0

    def clock(self) -> float:
        return self.t

    def wall(self) -> float:
        return 1_700_000_000 + self.t

    async def sleep(self, s: float) -> None:
        self.t += s
        await asyncio.sleep(0)


def _gamedata() -> Gamedata:
    return Gamedata(load_settings().gamedata_json)


def _squad(gd: Gamedata, p: pb.Player, level: int | None = None) -> pvp.Squad:
    """`p`'s defense squad; with `level`, its units at that level (a squad the enemies get turns against)."""
    sq = pvp.defense_squad(gd, p)
    if level is None:
        return sq
    units = []
    for u in sq.units:
        u2 = pb.Unit()
        u2.CopyFrom(u)
        u2.level = level
        units.append(u2)
    return pvp.Squad(units=tuple(units), leader=sq.leader, spells=sq.spells)


def pvp_battle(gd: Gamedata) -> pb.BattleLib_Bootstrap:
    """Two population players' squads: the attacker a connected human on auto, the defender (En) the engine's."""
    a, b = opponents.population_players()[:2]
    bs = pvp.pvp_bootstrap(gd, a, _squad(gd, a), b, _squad(gd, b))
    bs.players[0].enable_auto = True
    return bs


def campaign_battle(gd: Gamedata) -> pb.BattleLib_Bootstrap:
    """A campaign battle whose enemies play li, against a population squad 25 levels below them: the enemies act."""
    for c in gd.table("campaign"):
        for mi, mp in enumerate(c.get("maps") or ()):
            for ni, node in enumerate(mp.get("nodes") or ()):
                for bi, bd in enumerate(node.get("battles") or ()):
                    level = int((bd.get("enemyStats") or {}).get("level", 0))
                    if int(bd.get("enemyAi", 0)) == LI and level >= 60:
                        p = opponents.population_players()[0]
                        sq = _squad(gd, p, level - 25)
                        bs = campaign.build_bootstrap(gd, p, (int(c["id"]), mi, ni, bi),
                                                      [player_unit(gd, u) for u in sq.units],
                                                      [player_spell(gd, s, i) for i, s in enumerate(sq.spells)],
                                                      sq.leader)
                        for player in bs.players:
                            player.enable_auto = True
                            player.ai_content_id = player.ai_content_id or EN
                        return bs
    raise AssertionError("no campaign battle with li enemies of level 60+")


# appended to a level's script: the random numbers each searched decision goes on with, by the function drawing them
# (numbered as first seen): "PEEK T <n>" at a try's forced decision, "PEEK R <n>" at the real one (the battle's own
# stream: the real turn's dice). A try's prints are stubbed, so they are held and printed with the real decision.
PEEK_PROBE = (
    ';(function(){var G=Function("return this")(),d=G.__sDecide,n=0,held=[];'
    'function id(f){return f.__peekId||(f.__peekId=++n)}'
    'G.__sDecide=function(ai,unit){var S=G.__SEARCH,forced=S.mode==="force"&&unit===S.unit&&S.trySeed!==null,'
    'isReal=S.real,out=d.apply(this,arguments);'
    'if(forced)held.push("PEEK T "+id(Math.random));'
    'if(isReal){held.push("PEEK R "+id(Math.random));while(held.length)G.Extern_DebugPrint(held.shift())}'
    'return out}})()'
)

# appended to a level's script: "PROBED" whenever the search starts on an update (it reads the clock before it copies
# the battle; nothing else in the script reads it)
SEARCH_START_PROBE = ';(function(){var now=Date.now,G=Function("return this")();' \
                     'Date.now=function(){G.Extern_DebugPrint("PROBED");return now()}})()'


async def _play(aiohttp_client, monkeypatch, bs: pb.BattleLib_Bootstrap, level: str, battle_id: str,
                probe: str = "", auto: bool = True, stop=None) -> dict:
    """`bs` through the battle server at `level` with the original engine (the level scripts as the battle server builds
    them, `probe` appended), the human (team 0's player) on auto (or, with `auto` False, never acting), to its end or
    until `stop`(an update's results), on virtual time."""
    monkeypatch.setattr(battle_mod, "END_LINGER_S", 0.2)
    s = load_settings()
    gd = _gamedata()
    scripts = {lv: js + (probe if lv != "original" else "")
               for lv, js in insearch.level_scripts(bytes(gd.raw["battleScript"]), smart_ai.imit_model()).items()}
    reports: list[pb.MultiplayerBattleEndRequest] = []
    game = web.Application()

    async def battle_end(request: web.Request) -> web.Response:
        reports.append(pb.MultiplayerBattleEndRequest.FromString(await request.read()))
        return web.Response(text="ok")

    game.router.add_post("/internal/multiplayer_battle_end", battle_end)
    game_client = await aiohttp_client(game)
    settings = BattleServerSettings(host="127.0.0.1", port=0, secret=SECRET,
                                    game_url=str(game_client.make_url("")).rstrip("/"),
                                    engine=EngineCommand.from_setting(s.engine_cmd), gamedata_json=s.gamedata_json)
    app = create_app(settings, scripts, default_ai=EN)
    vt = VirtualTime()
    app[SERVER].battle_factory = functools.partial(battle_mod.Battle, clock=vt.clock, sleep=vt.sleep, wall=vt.wall)
    client = await aiohttp_client(app)
    human = next(p.player_id for p in bs.players if p.team_id == 0)  # PvP: player 0; PvE: player 1 (the enemy is 0)
    body = {"battle_id": battle_id, "kind": "test", "report_token": "report", "ai_level": level,
            "bootstrap": base64.b64encode(bb.bootstrap_bytes(bs)).decode(),  # as every battle start serializes it
            "players": [{"player_id": human, "token": "tok0", "public_id": "P0"}]}
    assert (await client.post("/internal/battles", json=body, headers=internal_headers(SECRET))).status == 200
    ws = await client.ws_connect(f"/?battle_id={battle_id}&player_token=tok0")
    await ws.send_str("rc:1")
    while (await asyncio.wait_for(ws.receive(), 120)).data != "rc:3":
        pass
    if auto:
        await ws.send_bytes(PM(auto_battle=PM.AutoBattle(enabled=True)).SerializeToString())
    await ws.send_str("rc:5:0:4:1")  # 4x speed
    logs: list[str] = []
    casts: list[tuple] = []
    acked: set[int] = set()
    refused: list = []
    while True:
        msg = await asyncio.wait_for(ws.receive(), 300)
        if msg.type == WSMsgType.BINARY:
            results = pb.BattleLib_UpdateResultList.FromString(msg.data).results
            logs += [line for r in results for line in r.debug_logs]
            refused += [u for r in results for u in r.use_ability_responses if u.player_id == 1 and not u.success]
            casts += [(c.source_type, c.source_id, c.ability_id) for r in results for c in r.cast_starts]
            for r in results:  # the client plays each encounter's cinematic, then tells the engine
                for e in r.encounters_started:
                    if e not in acked:
                        acked.add(e)
                        await ws.send_bytes(PM(cinematic_done=PM.CinematicDone(encounter_index=e)).SerializeToString())
                        await ws.send_bytes(PM(encounter_transition_done=PM.EncounterTransitionDone(
                            encounter_index=e)).SerializeToString())
            if any(r.HasField("battle_ended") for r in results):
                break
            if stop and stop(results):
                return {"reports": reports, "logs": logs, "refused": refused, "casts": casts}
        elif msg.type != WSMsgType.TEXT:
            raise AssertionError(f"socket closed early: {msg}")
    for _ in range(100):  # reported, and closed: its engine process ended before the test's loop does
        if reports and not app[SERVER].battles:
            break
        await asyncio.sleep(0.1)
    return {"reports": reports, "logs": logs, "refused": refused, "casts": casts}


def _searches(logs: list[str]) -> list[list[str]]:
    """The SEARCH lines without their milliseconds (insearch.js: SEARCH <n> <ms> <records> <missed> <options>)."""
    return [parts[:2] + parts[3:] for parts in (line.split() for line in logs if line.startswith("SEARCH "))]


@pytest.mark.parametrize("level", ["mid", "high"])
async def test_a_pvp_defender_searches_inside_the_engine_and_replays_the_same(aiohttp_client, monkeypatch, server,
                                                                                 level):
    """At mid and high the PvP defender plays ImitAi searching inside the script: the battle ends and is reported, the
    engine refuses none of its casts, and the same battle id plays the same battle again (what a result checked by a
    replay needs)."""
    bs = pvp_battle(_gamedata())  # one bootstrap for both: the replay must be the same battle
    one = await _play(aiohttp_client, monkeypatch, bs, level, f"pvp-{level}")
    assert len(one["reports"]) == 1 and not one["refused"]
    searched = _searches(one["logs"])
    assert searched, "the defender never searched"
    two = await _play(aiohttp_client, monkeypatch, bs, level, f"pvp-{level}")
    assert two["casts"] == one["casts"]
    assert two["reports"][0].winning_team_id == one["reports"][0].winning_team_id
    assert _searches(two["logs"]) == searched


async def test_nothing_is_searched_while_a_human_is_choosing(aiohttp_client, monkeypatch, server):
    """While a human's unit has the turn there is no AI decision to search: copying and trying the battle on every one
    of those updates kept the engine busy all through the turn (a quarter of a second each on a phone)."""
    bs = pvp_battle(_gamedata())
    bs.players[0].enable_auto = False
    seen = {"turn": None, "idled": False, "probed": 0}

    def stop(results) -> bool:
        """The human's first turn is over (or something was searched in it)."""
        for r in results:
            if r.HasField("unit_turn_started"):
                if seen["turn"] not in (None, r.unit_turn_started.unit_id):  # the same unit: its time was extended
                    return True
                if r.unit_turn_started.player_id == 0:
                    seen["turn"] = r.unit_turn_started.unit_id
                continue  # the update that began the turn may have searched: the turn might have been the engine's
            if seen["turn"] is not None:
                if r.HasField("player_turn_idled"):
                    seen["idled"] = True
                    return True
                seen["probed"] += list(r.debug_logs).count("PROBED")
        return seen["probed"] > 0

    played = await _play(aiohttp_client, monkeypatch, bs, "mid", "pvp-wait", probe=SEARCH_START_PROBE, auto=False,
                         stop=stop)
    assert "PROBED" in played["logs"], "the search never started: the probe sees nothing"
    assert not seen["probed"]
    assert seen["idled"], "the human's turn did not run out: too little of it was watched"


async def test_a_pve_enemy_searches_with_a_team_health_it_trusts(aiohttp_client, monkeypatch, server):
    """A browser's PvE battle at mid: the enemies (li) play the level's script, which searches their decisions (some
    with options to try), never refuses the team health (no SQUADS line), and the battle ends and is reported."""
    r = await _play(aiohttp_client, monkeypatch, campaign_battle(_gamedata()), "mid", "pve-mid")
    logs = r["logs"]
    searches = [line.split() for line in logs if line.startswith("SEARCH ")]
    assert any(line.startswith("INSEARCH ") for line in logs)
    assert searches and any(int(s[-1]) > 1 for s in searches), searches[:5]
    assert not [line for line in logs if line.startswith(("SQUADS", "UNSEARCHED"))]
    assert r["reports"]


@pytest.mark.parametrize("level", ["mid", "high"])
async def test_a_searched_try_goes_on_with_the_real_dice_only_at_high(aiohttp_client, monkeypatch, server, level):
    """In the level's script on the battle server (a browser's PvE battle): a try's forced turn draws the battle's own
    numbers, the dice the real turn will roll, only at high; at mid its own from the decision on."""
    r = await _play(aiohttp_client, monkeypatch, campaign_battle(_gamedata()), level, f"peek-{level}",
                    probe=PEEK_PROBE)
    peeks = [line.split()[1:] for line in r["logs"] if line.startswith("PEEK ")]
    tries = {int(n) for k, n in peeks if k == "T"}
    real = {int(n) for k, n in peeks if k == "R"}
    assert tries and real, "no searched decision"
    assert (tries <= real) if level == "high" else not (tries & real)
