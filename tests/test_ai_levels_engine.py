"""The AI levels in the original engine, through the battle server (the way a PvP battle and a browser's PvE battle
are played): a planned PvP defender plays a battle to its end; the planner's tries know their casts' dice only at high
(peek); a PvE enemy plays the level's script, which searches its decisions with a team health it trusts, its tries
going on with the real dice only at high.

Needs the battle host (cas_jit and the engine library), the client content set and the `lookahead` extra; skipped
where one is missing."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json

import pytest
from aiohttp import WSMsgType, web

from arcane_server import battle_bootstrap as bb
from arcane_server import battle_script, opponents, smart_ai
from arcane_server.battle_server import battle as battle_mod
from arcane_server.battle_server import insearch, lookahead
from arcane_server.battle_server.engine import EngineCommand
from arcane_server.battle_server.server import SECRET_HEADER, SERVER, BattleServerSettings, create_app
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
    return (not client_data_missing() and not EngineCommand.from_setting(s.engine_cmd).problems()
            and importlib.util.find_spec("py_mini_racer") is not None)


pytestmark = pytest.mark.skipif(not _ready(), reason="needs the battle host, the client content set and the "
                                                     "lookahead extra")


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


async def _play(aiohttp_client, monkeypatch, bs: pb.BattleLib_Bootstrap, level: str, battle_id: str,
                planner_factory=None, probe: str = "") -> dict:
    """`bs` through the battle server at `level` with the original engine (the level scripts as the battle server builds
    them, `probe` appended), the human (team 0's player) on auto, to its end."""
    monkeypatch.setattr(battle_mod, "END_LINGER_S", 0.2)
    # game time 40x real time (the battle server advances the engine by real time x the players' speed): a battle in
    # tens of seconds; the planner's and the search's decisions take no game time either way
    monkeypatch.setattr(battle_mod.Battle, "speed", lambda self: 40.0)
    s = load_settings()
    gd = _gamedata()
    raw = bytes(gd.raw["battleScript"])
    units = [u["id"] for u in gd.raw["unit"]]
    level_scripts = {lv: battle_script.encode(battle_script.decode(
        insearch.client_script(raw, smart_ai.imit_model(), units, lv)) + probe, 0) for lv in ("ml", "mid", "high")}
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
    app = create_app(settings, battle_script.fixed_script(raw), level_scripts, default_ai=EN)
    planners: list = []
    if planner_factory is not None:
        app[SERVER].planner_factory = lambda script, peek: planners.append(planner_factory(script, peek)) or planners[-1]
    client = await aiohttp_client(app)
    human = next(p.player_id for p in bs.players if p.team_id == 0)  # PvP: player 0; PvE: player 1 (the enemy is 0)
    body = {"battle_id": battle_id, "kind": "test", "report_token": "report", "ai_level": level,
            "bootstrap": base64.b64encode(bb.bootstrap_bytes(bs)).decode(),  # as every battle start serializes it
            "players": [{"player_id": human, "token": "tok0", "public_id": "P0"}]}
    assert (await client.post("/internal/battles", json=body, headers={SECRET_HEADER: SECRET})).status == 200
    ws = await client.ws_connect(f"/?battle_id={battle_id}&player_token=tok0")
    await ws.send_str("rc:1")
    while (await asyncio.wait_for(ws.receive(), 120)).data != "rc:3":
        pass
    await ws.send_bytes(PM(auto_battle=PM.AutoBattle(enabled=True)).SerializeToString())
    logs: list[str] = []
    acked: set[int] = set()
    refused: list = []
    while True:
        msg = await asyncio.wait_for(ws.receive(), 300)
        if msg.type == WSMsgType.BINARY:
            results = pb.BattleLib_UpdateResultList.FromString(msg.data).results
            logs += [line for r in results for line in r.debug_logs]
            refused += [u for r in results for u in r.use_ability_responses if u.player_id == 1 and not u.success]
            for r in results:  # the client plays each encounter's cinematic, then tells the engine
                for e in r.encounters_started:
                    if e not in acked:
                        acked.add(e)
                        await ws.send_bytes(PM(cinematic_done=PM.CinematicDone(encounter_index=e)).SerializeToString())
                        await ws.send_bytes(PM(encounter_transition_done=PM.EncounterTransitionDone(
                            encounter_index=e)).SerializeToString())
            if any(r.HasField("battle_ended") for r in results):
                break
        elif msg.type != WSMsgType.TEXT:
            raise AssertionError(f"socket closed early: {msg}")
    return {"planners": planners, "reports": reports, "logs": logs, "refused": refused}


class CountingPlanner(lookahead.Planner):
    """The real planner, keeping each plan."""

    def __init__(self, fixed: bytes, peek: bool = False) -> None:
        super().__init__(fixed, peek=peek)
        self.plans: list[dict] = []

    def plan(self, *args, **kw) -> dict:
        p = super().plan(*args, **kw)
        self.plans.append(p)
        return p


async def test_a_planned_pvp_defender_plays_a_battle_to_its_end(aiohttp_client, monkeypatch, server):
    """At mid the lookahead plays the PvP defender: it plans the defender's turns, the engine takes its casts, and the
    battle ends and is reported."""
    r = await _play(aiohttp_client, monkeypatch, pvp_battle(_gamedata()), "mid", "pvp-mid", CountingPlanner)
    plans = r["planners"][0].plans
    assert [p for p in plans if "none" not in p], "the planner chose no cast"
    assert r["reports"] and not r["refused"]


# the first random number a try's cast draws (laTry itself, its act recording it), beside the replayed battle's own
# next one and a try's fresh first one
FRESH_JS = r"""
(function (req) {
  laReplay(req);
  var real = Math.random();
  LA.eng.reseed((req.seed * 7919 + (req.calls.length + 1) * 104729 + 1) >>> 0, false);
  var fresh = Math.random(), got = null;
  laTry(req, function () { got = Math.random(); }, 0, 1);
  return JSON.stringify({ real: real, fresh: fresh, cast: got });
})
"""


class FreshPlanner(lookahead.Planner):
    """The planner, recording at its first plan which numbers a try's cast draws (FRESH_JS)."""

    def __init__(self, fixed: bytes, peek: bool = False) -> None:
        super().__init__(fixed, horizon=1, rollouts=1, peek=peek)
        self.seen: dict | None = None

    def plan(self, calls, seed, player, team, players, *args, **kw) -> dict:
        if self.seen is None:
            req = self.request(calls, seed, player, team, players)
            with self._lock:
                self.seen = json.loads(self.ctx.eval(f"({FRESH_JS})({json.dumps(req)})", timeout=60_000))
        return super().plan(calls, seed, player, team, players, *args, **kw)


@pytest.mark.parametrize("level", ["mid", "high"])
async def test_a_planners_try_knows_its_casts_dice_only_at_high(aiohttp_client, monkeypatch, server, level):
    """A try's cast draws the try's fresh numbers, not the replayed battle's own (the dice the real cast will roll),
    except at high (peek)."""
    r = await _play(aiohttp_client, monkeypatch, pvp_battle(_gamedata()), level, f"fresh-{level}", FreshPlanner)
    seen = r["planners"][0].seen
    assert seen["real"] != seen["fresh"]
    assert seen["cast"] == (seen["real"] if level == "high" else seen["fresh"])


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
