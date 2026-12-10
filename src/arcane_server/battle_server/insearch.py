"""A search inside the battle script itself (js/insearch.js): what a client's local battle could run. This module
builds the script with it (mode noop, a search that tries and then lets the AI choose, plays the stock battle
exactly in the original engine: the gate it was checked with)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from arcane_server import battle_script, smart_ai

JS = Path(__file__).parent / "js" / "insearch.js"
BATTLE_API = Path(__file__).parent / "js" / "battle_api.js"  # the script's objects by what they are
TEAM_HP = Path(__file__).parent / "js" / "team_hp.js"  # the health a try is scored by, before the search
# the script's one call of a unit's AI decision (Battle_TryBeginNextTurn's turn code): the search decides there
DECISION_CALL = "(n=this.Nv.Yv(t))"
# the script's entry points and the native side's externs by their names in the script
BINDINGS = json.loads((Path(__file__).parent / "js" / "engine_bindings.json").read_text(encoding="utf-8"))


def _extern(native: str) -> str:
    return next(g for g, n in BINDINGS["externs"].items() if n == native)


def _code() -> str:
    """battle_api.js, team_hp.js and insearch.js without their comments, indentation and line breaks (smaller, and a fix list line holds it: the
    battle script has none either; the file has no "//" in a string and no statement that needs a line break to end:
    tests/test_insearch.py)."""
    out = []
    for line in BATTLE_API.read_text(encoding="utf-8").splitlines() + TEAM_HP.read_text(encoding="utf-8").splitlines() + JS.read_text(encoding="utf-8").splitlines():
        code = re.sub(r"(^|\s)//.*$", "", line).strip()
        if code:
            out.append(code)
    return "".join(out)


def inject_search(js: str, mode: str = "search", team: int | None = None, topk: int = 3, horizon: int = 1,
                  rollouts: int = 1, seed: int = 1, peek: bool = False) -> str:
    """The script text with the search. Mode "search": the decisions of every unit whose AI is ImitAi (the script
    must have it: smart_ai.inject_smart_ai imit_model, a scoring model); its model's topk best options are tried, each
    played on `horizon` turns `rollouts` times, and the best by health margin is played; `peek` (the high AI level):
    the forced turn draws the battle's own random numbers (the real turn's dice), private ones only from the next turn
    on. Mode "noop": the decisions
    of `team`'s units are tried 3 times, then the AI chooses (the gate)."""
    if mode not in ("noop", "search"):
        raise ValueError(f"mode {mode!r}: noop or search")
    if (mode == "noop") != (team is not None):
        raise ValueError("mode noop searches a team's decisions (team), mode search ImitAi's (no team)")
    if js.count(DECISION_CALL) != 1:
        raise ValueError(f"the script has {js.count(DECISION_CALL)} decision calls {DECISION_CALL!r}, not one")
    conf = {"mode": mode, "team": team, "topk": topk, "horizon": horizon, "rollouts": rollouts, "seed": seed,
            "peek": peek}
    code = (_code()
            .replace("__CONF__", json.dumps(conf, separators=(",", ":")))
            .replace("__TRY__", BINDINGS["entries"]["Battle_TryBeginNextTurn"])
            .replace("__EXTERNS__", json.dumps(sorted(BINDINGS["externs"]), separators=(",", ":")))
            .replace("__SPAWN__", _extern("Extern_SpawnUnit_V2"))
            .replace("__ENDED_TEAM__", _extern("Extern_SetBattleEndedTeam"))
            .replace("__ENDED__", _extern("Extern_BattleEnded_V2")))
    return js.replace(DECISION_CALL, "(n=__sDecide(this.Nv,t))") + ";" + code


def search_script(script: bytes, **kw) -> bytes:
    """An encoded script (the fixed one for mode "noop", with ImitAi for "search") with the search, encoded for an
    engine."""
    return battle_script.encode(inject_search(battle_script.decode(script), **kw), 9)


# The search budget of each AI level, the same wherever a battle runs: a client's local battles and every battle
# server's. topk: the model's best options tried; horizon: turns each try plays; rollouts: tries per option; peek
# (high): the forced turn draws the battle's own dice. Measured on 171 maxed mirror matchups x 2 seats x 3 seeds, the
# defender's win rate against the stock AI: mid 65.0%, high 74.6% (+4.4 points [+1.3, +7.5] over high with horizon
# 1), a decision 1.3x mid's time (on a phone mid's median is 249 ms). No budget without peek beat mid's (horizon 4,
# 5 options or every option: within +-1 point).
SEARCH_BUDGETS: dict[str, dict] = {
    "mid": {"topk": 3, "horizon": 1, "rollouts": 1, "peek": False},
    "high": {"topk": 3, "horizon": 4, "rollouts": 1, "peek": True},
}


def _level_js(fixed: bytes, model: dict, level: str, seed: int) -> str:
    """The decoded script of an AI level above original: ImitAi playing `model` (only SmartAi's preset it extends),
    the PvE enemies' AIs (smart_ai.PVE_ENEMY_AIS, li / oi) made _ImitAiPve, and at mid / high the level's search
    (SEARCH_BUDGETS), its tries seeded by `seed`."""
    if level not in ("ml", *SEARCH_BUDGETS):
        raise ValueError(f"AI level {level!r}")
    imit = battle_script.decode(smart_ai.inject_smart_ai(fixed, imit_model=model, presets=(0,), compress_level=0))
    js = smart_ai.remap_ais(imit, smart_ai.PVE_ENEMY_AIS, "_ImitAiPve")
    if level in SEARCH_BUDGETS:
        js = inject_search(js, mode="search", seed=seed, **SEARCH_BUDGETS[level])
    return js


def client_script(original: bytes, model: dict, unit_ids, level: str = "mid") -> bytes:
    """What a client's local battles run at an AI level (config.AI_LEVELS): the original script fixed
    (battle_script.fixed_script); above it, the level's script (_level_js) with the model's keys' unit ids shortened
    (smart_ai.id_modulus over `unit_ids`: the content's units; a client's script slot is small). Encoded
    (battle_script.write_script puts it into a gamedata, past the original's slot when it is larger)."""
    fixed = battle_script.fixed_script(original)
    if level == "original":
        return fixed
    units = set(unit_ids) | {int(u) for u in re.findall(r"case (\d{12,}):return new ", battle_script.decode(fixed))}
    return battle_script.encode(_level_js(fixed, {**model, "id_mod": smart_ai.id_modulus(units)}, level, 1), 9)


def level_scripts(original: bytes, model: dict) -> dict[str, str]:
    """The decoded script a battle server runs at each AI level (config.AI_LEVELS): the fixed script at original,
    the level's script (_level_js, as a client's) above it, its search's tries drawing the battle's own seed (seed 0:
    seeding.seeded_js's __battleSeed). The server sets a PvP-kind defender's AI to smart_ai.IMIT_AI_ID above
    original. A battle server's clients only show its updates, so this script may be larger than a client's slot."""
    fixed = battle_script.fixed_script(original)
    return {"original": battle_script.decode(fixed),
            **{level: _level_js(fixed, model, level, 0) for level in ("ml", *SEARCH_BUDGETS)}}
