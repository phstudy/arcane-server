"""Prince Eric's finisher in Ursula's raid, in the client's own battle engine: the button is offered only when Big Ursula
is at 5% of her health or less; it plays the battle's event cinematic and defeats her, which wins the battle. Auto
battle leaves it to the player.

Needs the battle host (cas_jit and the engine library); skipped where it is not set up."""

from __future__ import annotations

import asyncio

import pytest

from arcane_server import battle_bootstrap as bb
from arcane_server.battle_server.engine import EngineCommand, EngineProcess
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import raids
from arcane_server.proto import serverproto_pb2 as pb

from synthetic_archive import synthetic_archive  # noqa: E402,F401  (fixture)

pytestmark = [
    pytest.mark.usefixtures("synthetic_archive"),
    pytest.mark.skipif(bool(EngineCommand.from_setting(load_settings().engine_cmd).problems()),
                       reason="battle engine helper cannot run here"),
]

BIG_URSULA = 6407705065387919
HEROIC = 5
PM = pb.BattleLib_PlayerMessage
NOW = 1_700_000_000  # the wall clock the engine is given (turn timers only), fixed


def _last_phase(game, health: float) -> pb.BattleLib_Bootstrap:
    """The heroic battle with only Big Ursula left, at `health`, against Prince Eric alone (hard to beat, harmless)."""
    info, gd = raids.RAIDS[raids.URSULA], game.gamedata
    st = {"tier": HEROIC, "enemies": raids._new_enemies(gd, info, HEROIC)}
    for e in st["enemies"]:
        e["hp"] = health if e["def"] == BIG_URSULA else 0.0
    [bi] = raids.battle_indices(info)
    eric = bb.player_unit(gd, pb.Unit(definition_id=raids.PRINCE_ERIC, level=90, rarity=7, gear_tier=9))
    eric.health, eric.offense, eric.speed = eric.health * 1000, 1, eric.speed * 3
    res, _ = raids.build_battle(game, raids.Ctx("", info, st, 0), bi, [eric], [], raids.PRINCE_ERIC, 90)
    return pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes)


async def _fight(gd: Gamedata, bs: pb.BattleLib_Bootstrap, *, auto: bool = False) -> dict:
    """60 seconds of the battle. Eric uses the finisher as soon as the engine offers it, or fights by himself with
    `auto`. What happened: his other casts, whether it was offered, whether the cinematic played, the winning team."""
    human = next(p for p in bs.players if p.is_human)
    [slot] = [a.id for a in human.squads[0].units[0].abilities if a.battle_granted_id == raids.ERIC_FINISHER]
    players = [p.player_id for p in bs.players]
    for p in bs.players:
        p.enable_auto = True
    seen: dict = {"casts": 0, "offered": False, "cinematic": False, "winner": None}
    engine = EngineProcess(EngineCommand.from_setting(load_settings().engine_cmd))
    await engine.start(bytes(gd.raw["battleScript"]))
    try:
        eid = await engine.init()
        await engine.bootstrap(eid, bb.bootstrap_bytes(bs))
        await engine.begin(eid)

        async def tell(pids: list[int], msg: pb.BattleLib_PlayerMessage) -> None:
            for pid in pids:
                await engine.message(eid, pid, msg.SerializeToString())

        for pid in players:
            await tell([pid], PM(auto_battle=PM.AutoBattle(enabled=auto or pid != human.player_id)))
        units: dict[int, int] = {}  # character -> its unit id in the battle
        t = 0.0
        while t < 60:
            buf = await engine.update(eid, 0.2, 0.1, NOW + int(t))
            t += 0.2
            for r in pb.BattleLib_UpdateResultList.FromString(buf).results if buf else ():
                units.update({s.unit_content_id: s.unit_id for s in r.spawns})
                for e in r.encounters_started:
                    await tell(players, PM(cinematic_done=PM.CinematicDone(encounter_index=e)))
                    await tell(players, PM(encounter_transition_done=PM.EncounterTransitionDone(encounter_index=e)))
                seen["casts"] += sum(c.source_id == units.get(raids.PRINCE_ERIC) and c.ability_id != slot
                                     for c in r.cast_starts)
                if any(c.ability_id == slot for h in r.hands if h.player_id == human.player_id for c in h.hand):
                    seen["offered"] = True
                if r.HasField("event_cinematic_start"):
                    seen["cinematic"] = True
                    await tell(players, PM(event_cinematic_done=PM.EventCinematicDone(
                        event_index=r.event_cinematic_start.event_index)))
                if r.HasField("battle_ended"):
                    seen["winner"] = r.battle_ended.winning_team
                    return seen
            if seen["offered"] and not auto and not seen["cinematic"]:
                await tell([human.player_id], PM(casts=[PM.Cast(
                    source_type=1, source_id=units[raids.PRINCE_ERIC], ability_id=slot,
                    target_unit=units[BIG_URSULA])]))
        return seen
    finally:
        await engine.close()


def _run(server, health: float, **kw) -> tuple[dict, int]:
    from arcane_server.app import GAME

    bs = _last_phase(server.app[GAME], health)
    team = next(p.team_id for p in bs.players if p.is_human)
    return asyncio.run(_fight(Gamedata(load_settings().gamedata_json), bs, **kw)), team


@pytest.mark.parametrize("health", [0.5, 0.06])
def test_the_finisher_is_not_offered_above_five_percent(server, health):
    seen, _ = _run(server, health)
    assert not seen["offered"] and not seen["cinematic"] and seen["winner"] is None


def test_the_finisher_defeats_big_ursula_at_five_percent(server):
    seen, team = _run(server, 0.04)
    assert seen["offered"] and seen["cinematic"] and seen["winner"] == team


def test_auto_battle_leaves_the_finisher_to_the_player(server):
    seen, _ = _run(server, 0.04, auto=True)
    assert seen["offered"] and seen["casts"] and not seen["cinematic"]
