"""The battle engine reports a unit's end state (BattleEnded.unit_results: the client sends them as its battle result's
units, the battle server as its report) only for units the bootstrap gives a persistent id. A PvP-shaped battle
(pvp.pvp_bootstrap: PvP, KOTH, friendly brawls, Summoner Showdown, club war) therefore numbers every squad unit, as the
original raid battles do: a club war battle without them was settled as lost whatever happened (no defender reported
dead), so a won attack scored for the defending club and left its squad standing.

The engine part needs the battle host (cas_jit and the engine library); skipped where it is not set up."""

from __future__ import annotations

import asyncio

import pytest

from arcane_server.battle_server.engine import EngineCommand, EngineProcess
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import pvp
from arcane_server.proto import serverproto_pb2 as pb

from synthetic_archive import USER_ID, member_id  # noqa: E402
from synthetic_archive import synthetic_archive  # noqa: E402,F401  (fixture)

pytestmark = pytest.mark.usefixtures("synthetic_archive")

PM = pb.BattleLib_PlayerMessage
BOOST = 1000  # the attackers' offense, health and defense multiplier: the battle ends quickly, team 0 winning
NOW = 1_700_000_000  # the wall clock the engine is given (turn timers only), fixed


def _squad_units(bs: pb.BattleLib_Bootstrap):
    return [(p.team_id, u) for p in bs.players for sq in p.squads for u in sq.units]


@pytest.fixture
def bootstrap(server) -> pb.BattleLib_Bootstrap:
    from arcane_server.app import GAME

    game = server.app[GAME]
    gd = game.gamedata
    me, opp = game.player(USER_ID), game.player(member_id(1, 0))  # a member of another club
    return pvp.pvp_bootstrap(gd, me, pvp.pvp_squad(gd, me), opp, pvp.defense_squad(gd, opp))


def test_every_squad_unit_has_a_persistent_id(bootstrap):
    ids = [u.persistent_id for _, u in _squad_units(bootstrap)]
    assert len(ids) == 10 and 0 not in ids and len(set(ids)) == len(ids)


def _engine_runs() -> bool:
    return not EngineCommand.from_setting(load_settings().engine_cmd).problems()


async def _unit_results(gd: Gamedata, bs: pb.BattleLib_Bootstrap) -> tuple[int, set[int]]:
    """Run the battle (team 0 boosted, everyone on auto) to its end: (winning team, persistent ids reported)."""
    for team, u in _squad_units(bs):
        if team == 0:
            u.offense, u.health, u.defense = u.offense * BOOST, u.health * BOOST, u.defense * BOOST
    for p in bs.players:
        p.enable_auto = True
    engine = EngineProcess(EngineCommand.from_setting(load_settings().engine_cmd))
    await engine.start(bytes(gd.raw["battleScript"]))
    try:
        eid = await engine.init()
        await engine.bootstrap(eid, bs.SerializeToString())
        await engine.begin(eid)
        players = [p.player_id for p in bs.players]
        for pid in players:
            await engine.message(eid, pid, PM(auto_battle=PM.AutoBattle(enabled=True)).SerializeToString())
        acked: set[int] = set()
        t = 0.0
        while t < 900:
            buf = await engine.update(eid, 0.4, 0.1, NOW + int(t))
            t += 0.4
            for r in pb.BattleLib_UpdateResultList.FromString(buf).results if buf else ():
                for e in r.encounters_started:
                    if e not in acked:
                        acked.add(e)
                        for pid in players:
                            await engine.message(eid, pid, PM(cinematic_done=PM.CinematicDone(
                                encounter_index=e)).SerializeToString())
                            await engine.message(eid, pid, PM(encounter_transition_done=PM.EncounterTransitionDone(
                                encounter_index=e)).SerializeToString())
                if r.HasField("battle_ended"):
                    return r.battle_ended.winning_team, {u.persistent_id for u in r.battle_ended.unit_results}
        raise AssertionError("the battle did not end")
    finally:
        await engine.close()


@pytest.mark.skipif(not _engine_runs(), reason="battle engine helper cannot run here")
def test_engine_reports_the_units_with_a_persistent_id(bootstrap):
    gd = Gamedata(load_settings().gamedata_json)
    bs = pb.BattleLib_Bootstrap.FromString(bootstrap.SerializeToString())
    winner, reported = asyncio.run(_unit_results(gd, bs))
    assert winner == 0 and reported == {u.persistent_id for _, u in _squad_units(bootstrap)}
    # the same battle without persistent ids: nothing reported (what the club war battles were sent before)
    bs = pb.BattleLib_Bootstrap.FromString(bootstrap.SerializeToString())
    for _, u in _squad_units(bs):
        u.persistent_id = 0
    winner, reported = asyncio.run(_unit_results(gd, bs))
    assert winner == 0 and reported == set()
