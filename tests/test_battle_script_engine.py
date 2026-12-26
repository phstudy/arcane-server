"""The battle script fixes (battle_script.FIXES) in the original engine: a battle that shows a fix's bug
(tests/fixtures/battle_script_bugs.json) fails without that fix and ends with it. The battle is seeded the way the
battle server seeds one (seeding.seeded_js), both sides on the default AI. Skipped where the battle host is not set
up (tools/battle_host.py setup) or the client content set is missing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from arcane_server import battle_bootstrap, battle_script
from arcane_server.ability_fixes import ABILITY_FIXES
from arcane_server.battle_server import seeding
from arcane_server.battle_server.engine import EngineCommand, EngineError, EngineProcess
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import pvp
from arcane_server.proto import serverproto_pb2 as pb

PM = pb.BattleLib_PlayerMessage
# One battle per case: the two sides (every unit maxed, a legal squad), the seed. Played with every fix but the
# case's own it fails (a script error, or a turn that never returns); with every fix it ends with a winner.
BUGS = json.loads((Path(__file__).parent / "fixtures/battle_script_bugs.json").read_text(encoding="utf-8"))["cases"]
NOW = 1_700_000_000  # the wall clock the engine is given (turn timers only), fixed
DT, UNSCALED_DT = 0.4, 0.1  # per update: battle time, wall time
MAX_UNSCALED_S = 300.0  # a battle still going after this many updates' wall time has not ended
TURN_TIMEOUT_S = 10.0  # an update takes milliseconds: one this long is a turn that never returns (a script loop)

pytestmark = [
    pytest.mark.requires_client_data,
    pytest.mark.skipif(bool(EngineCommand.from_setting(load_settings().engine_cmd).problems()),
                       reason="battle engine helper cannot run here"),
]


def _side(side: dict, pid: str) -> tuple[pb.Player, pvp.Squad]:
    units = [pb.Unit(definition_id=u["id"], rarity=u["rarity"], level=u["level"], gear_tier=u["gear_tier"],
                     gear_slot_equipped=u["gear_slots"], ability_level=u["ability_level"],
                     sorcerer_stone_id=u["stone"]) for u in side["units"]]
    spells = [pb.Spell(definition_id=s["id"], level=s["level"]) for s in side["spells"]]
    return pb.Player(id=pid, level=max(u["level"] for u in side["units"])), pvp.Squad(units, spells, side["leader"])


def bootstrap(gd: Gamedata, case: dict) -> bytes:
    """The case's battle as a PvP battle, both sides on auto with the default AI."""
    (p0, sq0), (p1, sq1) = _side(case["p0"], "p0"), _side(case["p1"], "p1")
    bs = pvp.pvp_bootstrap(gd, p0, sq0, p1, sq1)
    ai = int(gd.single("constants")["autobattleDefaultAiPlayer"])
    for p in bs.players:
        p.enable_auto, p.ai_content_id = True, ai
    return battle_bootstrap.bootstrap_bytes(bs)


async def play(js: str, boot: bytes, seed: int) -> str:
    """The battle to its end: "won 0" / "won 1", "error: ..." (the script threw, or a turn never returned), or
    "no end"."""
    engine = EngineProcess(EngineCommand.from_setting(load_settings().engine_cmd))
    await engine.start(battle_script.encode(seeding.seeded_js(js, seed), 1))
    try:
        eid = await engine.init()
        await engine.bootstrap(eid, boot)
        await engine.begin(eid)
        for pid in (0, 1):
            await engine.message(eid, pid, PM(auto_battle=PM.AutoBattle(enabled=True)).SerializeToString())
        acked: set[int] = set()
        t = 0.0
        while t < MAX_UNSCALED_S:
            try:
                buf = await asyncio.wait_for(engine.update(eid, DT, UNSCALED_DT, NOW + int(t)), TURN_TIMEOUT_S)
            except (EngineError, TimeoutError) as e:
                return f"error: {str(e).splitlines()[0] if str(e) else type(e).__name__}"
            t += UNSCALED_DT
            for r in pb.BattleLib_UpdateResultList.FromString(buf).results if buf else ():
                for e in r.encounters_started:
                    if e not in acked:
                        acked.add(e)
                        for msg in (PM(cinematic_done=PM.CinematicDone(encounter_index=e)),
                                    PM(encounter_transition_done=PM.EncounterTransitionDone(encounter_index=e))):
                            for pid in (0, 1):
                                await engine.message(eid, pid, msg.SerializeToString())
                if r.HasField("battle_ended"):
                    return f"won {r.battle_ended.winning_team}"
        return "no end"
    finally:
        await engine.close()  # a helper stuck in a turn is killed after its grace period


def script(raw: bytes, without: str = "") -> str:
    """The script with every fix but `without`, and without ability_fixes.py: a repaired ability takes a recorded battle
    another way."""
    js, repaired = battle_script.decode(raw), {name for name, *_ in ABILITY_FIXES}
    for f in battle_script.FIXES:
        if f.name != without and f.name not in repaired:
            js = js.replace(f.find, f.replace)
    return js


@pytest.mark.parametrize("case", BUGS, ids=[c["fix"] for c in BUGS])
async def test_each_fix_makes_its_battle_end(case):
    assert case["fix"] in {f.name for f in battle_script.FIXES}
    gd = Gamedata(load_settings().gamedata_json)
    raw = bytes(gd.raw["battleScript"])
    boot = bootstrap(gd, case)
    assert (await play(script(raw, case["fix"]), boot, case["seed"])).startswith("error: ")
    assert (await play(script(raw), boot, case["seed"])).startswith("won ")
    # what is served plays too
    assert (await play(battle_script.decode(battle_script.fixed_script(raw)), boot, case["seed"])).startswith("won ")
