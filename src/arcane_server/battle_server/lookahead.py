"""The lookahead defender: the mid and high AI levels on the battle server (config.ai_level).

The battle server plays an AI side as a manual player: the original engine waits for its casts, and the planner
picks each one by playing the options on in an embedded V8 (mini-racer, the `lookahead` extra) from the battle's own
state. That state is reached by replaying the entry calls the native side made, which the server's script records:

- `engine_script(fixed, seed)`: the script the original engine runs: Math.random and Duktape's sort pivots seeded
  (as engine_core.js seeds them), the fixed battle script, and a recorder that logs each entry call (`LA [g, args]`)
  to the update's debug logs.
- `recorded_calls(buf)` takes them out of an update and `without_records(buf)` is the update the clients get.
- `Planner` replays them and plans (js/lookahead.js).
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Iterable
from functools import cache
from pathlib import Path

from arcane_server import battle_script, smart_ai
from arcane_server.proto import serverproto_pb2 as pb

JS = Path(__file__).parent / "js"
BINDINGS = json.loads((JS / "engine_bindings.json").read_text(encoding="utf-8"))
RECORD_PREFIX = "LA "
TURN_PREFIX = "LT "  # a unit's turn starts (Extern_UnitTurnStart: {l: unit, bz: its seconds, ab: team})
# js/lookahead.js's answer for a turn start of the team that is not the planned player's unit (its owner, F5, is
# another: a summon the engine plays itself). Not an error; the server asks again on that unit's next turn, as ids are
# reused (a revived unit, a new summon takes the first free slot).
NOT_OURS = "not this player's unit's turn"
# its answer when the unit has no option this turn (stunned, silenced, every ability on cooldown): the engine plays
# the turn; not remembered, as the unit may have options on its next turn
NO_OPTION = "no option"
SORT_SEED_XOR = 0x5BD1E995  # engine_core.js seeds the sort pivots the same way

# engine_core.js's mulberry32; Duktape has no Math.imul: the 32-bit multiply written out (the same results)
_MULBERRY = ("var __im=function(a,b){var h=(a>>>16)&0xffff,l=a&0xffff;return(l*b+(((h*b)&0xffff)<<16))|0};"
             "var __mb=function(seed){var a=seed>>>0;return function(){a=(a+0x6d2b79f5)>>>0;var t=a;"
             "t=__im(t^(t>>>15),t|1);t^=t+__im(t^(t>>>7),t|61);return((t^(t>>>14))>>>0)/4294967296}};")
_TURN_START = next(g for g, n in BINDINGS["externs"].items() if n == "Extern_UnitTurnStart")
_NEXT_TURN_RECORD = RECORD_PREFIX + json.dumps([BINDINGS["entries"]["Battle_TryBeginNextTurn"]])[:-1] + ","
_RECORDER = """
;(function(){var G=Function('return this')();var S=G.Extern_DebugPrint;var ent=%s;
for(var i=0;i<ent.length;i++)(function(g){var f=G[g];if(typeof f!=='function')return;
 G[g]=function(){var a=Array.prototype.slice.call(arguments);S('%s'+JSON.stringify([g,a]));return f.apply(this,a)}})(ent[i]);
var ts=G['%s'];if(typeof ts==='function')G['%s']=function(u){S('%s'+JSON.stringify(u));return ts.apply(this,arguments)};
})();
"""


def engine_script(fixed: bytes, seed: int) -> bytes:
    """The battle script the original engine runs for a planned battle (seed: the battle's, 1..2^31-1)."""
    seed = (int(seed) & 0x7FFFFFFF) or 1
    prefix = ("var G=Function('return this')();" + _MULBERRY
              + f"Math.random=__mb({seed});G.__dukSortRandom=__mb(({seed}^{SORT_SEED_XOR})>>>0);\n")
    entries = sorted(set(BINDINGS["entries"].values()))
    js = (prefix + (JS / "duk_sort.js").read_text(encoding="utf-8") + battle_script.decode(fixed)
          + _RECORDER % (json.dumps(entries), RECORD_PREFIX, _TURN_START, _TURN_START, TURN_PREFIX))
    return battle_script.encode(js, 9)


def recorded_calls(buf: bytes) -> list[list]:
    out = []
    if buf:
        for r in pb.BattleLib_UpdateResultList.FromString(buf).results:
            out.extend(json.loads(line[len(RECORD_PREFIX):]) for line in r.debug_logs if line.startswith(RECORD_PREFIX))
    return out


def refused_casts(buf: bytes, players: Iterable[int]) -> list[tuple[int, int, int, int]]:
    """The casts of `players` the engine refused in an update: (source type, source id, ability id, failure code)."""
    out = []
    if buf:
        wanted = set(players)
        for r in pb.BattleLib_UpdateResultList.FromString(buf).results:
            out += [(u.source_type, u.source_id, u.ability_id, u.failure_code) for u in r.use_ability_responses
                    if u.player_id in wanted and not u.success]
    return out


def begun_turn(buf: bytes) -> dict | None:
    """The turn that began in an update and is the current one after it ({l: unit id, bz: its seconds, ab: team}), or
    None. A turn begins only in Battle_TryBeginNextTurn (the script's tl(), when no unit is acting), which fires the
    unit's start twice: at its start, then after its turn-start effects with bz grown by the time they took (12, then
    15), and passes the turn on in the same call when the unit dies at its start. A start fired in another entry is
    the current turn's again: the player's spell keeps the turn (Battle_UseAbility_V2 fires it with a fresh duration).
    The recorder logs each entry call before it runs, so a start belongs to the entry recorded last."""
    turn, in_next_turn = None, False
    if buf:
        for r in pb.BattleLib_UpdateResultList.FromString(buf).results:
            for line in r.debug_logs:
                if line.startswith(RECORD_PREFIX):
                    in_next_turn = line.startswith(_NEXT_TURN_RECORD)
                elif in_next_turn and line.startswith(TURN_PREFIX):
                    turn = json.loads(line[len(TURN_PREFIX):])
    return turn


def without_records(buf: bytes) -> bytes:
    """The update as the clients get it: the recorder's lines taken out of its debug logs."""
    if not buf:
        return buf
    lst = pb.BattleLib_UpdateResultList.FromString(buf)
    changed = False
    for r in lst.results:
        keep = [line for line in r.debug_logs if not line.startswith((RECORD_PREFIX, TURN_PREFIX))]
        if len(keep) != len(r.debug_logs):
            del r.debug_logs[:]
            r.debug_logs.extend(keep)
            changed = True
    return lst.SerializeToString() if changed else buf


def battle_seed(battle_id: str) -> int:
    """The seed of a planned battle's script (engine_script), from its id: 1..2^31-1."""
    return (int.from_bytes(hashlib.sha256(battle_id.encode()).digest()[:4], "little") & 0x7FFFFFFF) or 1


def manual(bootstrap: bytes, players: Iterable[int]) -> bytes:
    """The bootstrap with `players` as manual players (enable_auto off): the engine waits for their casts, and plays
    a unit's basic attack when its turn runs out without one."""
    bs = pb.BattleLib_Bootstrap.FromString(bootstrap)
    planned = set(players)
    for p in bs.players:
        if p.player_id in planned:
            p.enable_auto = False
    from arcane_server.battle_bootstrap import bootstrap_bytes

    return bootstrap_bytes(bs)


SOURCE_UNIT, SOURCE_PLAYER = 1, 2  # the script's yt.su / yt.ku: a unit's ability, a player's spell


def cast(plan: dict) -> bytes:
    """A plan's unit pick as the PlayerMessage the engine takes (source_type 1: a unit's ability; target 0: none)."""
    op = plan["options"][plan["best"]]
    msg = pb.BattleLib_PlayerMessage()
    msg.casts.add(source_type=SOURCE_UNIT, source_id=plan["unit"], ability_id=op["ability"], target_unit=op["target"])
    return msg.SerializeToString()


def spell_cast(plan: dict, player: int) -> bytes | None:
    """A plan's spell as the PlayerMessage the engine takes (source_type 2: the player's spell, cast while one of its
    units acts; the unit keeps its turn), or None when the plan casts none."""
    spell = plan.get("spell")
    if not spell:
        return None
    msg = pb.BattleLib_PlayerMessage()
    msg.casts.add(source_type=SOURCE_PLAYER, source_id=player, ability_id=spell["ability"], target_unit=spell["target"])
    return msg.SerializeToString()


def planner_script(fixed: bytes, rollout: dict | None = None, search: dict | None = None) -> str:
    """The planner's copy of the script: the server's fixed script with SmartAi's classes injected (their option
    list) and the training tools' host AI (smart_ai.inject_host_ai) with the rollout model, if any. No player of the
    battle has their ids, so the replayed battle plays as in the engine; with a rollout model each try makes the host
    AI the planned player's AI once the battle is replayed (js/lookahead.js laUseHostAi). With a search model, its
    scores of a unit's options (smart_ai.imit_scores_js) as __laScore: the planner tries only its best few (topk)."""
    js = _planner_script(fixed, json.dumps(rollout, sort_keys=True) if rollout is not None else "")
    # always defined: the script runs inside a function and only the names laInit exports reach the global scope
    return js + f";var __laScore={smart_ai.imit_scores_js(search) if search is not None else 'null'};"


@cache
def _planner_script(fixed: bytes, rollout_json: str) -> str:  # cached by the model's text (a dict is not hashable)
    rollout = json.loads(rollout_json) if rollout_json else None
    return smart_ai.inject_host_ai(battle_script.decode(smart_ai.inject_smart_ai(fixed, compress_level=0)), rollout)


HORIZON = 4  # turns a try plays past the decision (measured on maxed mirror matchups: the defender wins 68%, ImitAi 62%, the stock AI 49%)
ROLLOUTS = 4  # tries per option
MAX_HORIZON = 300  # engine_core's MAX_TURNS: a try plays to the battle's end
PLAN_TIMEOUT_S = 30.0


class Planner:
    """One V8 context with the planner loaded; `plan` is synchronous (run it in a worker thread)."""

    def __init__(self, fixed: bytes, rollout: dict | None = None, halving: bool = False, horizon: int = HORIZON,
                 rollouts: int = ROLLOUTS, timeout_s: float = PLAN_TIMEOUT_S, topk: int = 0,
                 search: dict | None = None, peek: bool = False) -> None:
        """rollout: an imitation model (the format of battle_server/imit_model.json) that plays the planned player's unit abilities in the
        tries instead of stock En; halving: successive halving of the tries (js/lookahead.js laValues); horizon: the
        turns each try plays (MAX_HORIZON: to the end); rollouts: tries per option; timeout_s: a plan's limit;
        topk with search (an imitation model): only the model's topk best unit options are tried (what a search
        inside a client's battle script could afford); peek (the high AI level): a try's cast rolls the dice the real
        cast will (js/lookahead.js laTry)."""
        if topk and search is None:
            raise ValueError("topk needs a search model")
        from py_mini_racer import MiniRacer  # the `lookahead` extra

        self.rollout, self.halving = rollout, halving
        self.horizon, self.rollouts, self.timeout_s, self.topk = horizon, rollouts, timeout_s, topk
        self.peek = peek

        self.ctx = MiniRacer()
        self._lock = threading.Lock()  # plan and close: never close the context under a running plan
        self._closed = False
        self.ctx.eval("var module=undefined;")
        for name in ("duk_sort.js", "battle_api.js", "team_hp.js", "engine_core.js", "lookahead.js"):
            self.ctx.eval((JS / name).read_text(encoding="utf-8"))
        self.ctx.eval(f"laInit({json.dumps(BINDINGS)},{json.dumps(planner_script(fixed, rollout, search))});")

    def request(self, calls: list[list], seed: int, player: int, team: int, players: list[int]) -> dict:
        """The request js/lookahead.js plans by (laPlan's req)."""
        return {"calls": calls, "seed": (int(seed) & 0x7FFFFFFF) or 1, "player": player, "team": team,
                "players": players, "horizon": self.horizon, "rollouts": self.rollouts, "halving": self.halving,
                "topk": self.topk, "peek": self.peek,
                "host_ai": smart_ai.HOST_AI_ID if self.rollout else 0}

    def plan(self, calls: list[list], seed: int, player: int, team: int, players: list[int]) -> dict:
        req = self.request(calls, seed, player, team, players)
        with self._lock:
            if self._closed:
                raise RuntimeError("planner closed")
            return json.loads(self.ctx.eval(f"laPlan({json.dumps(req)})", timeout=int(self.timeout_s * 1000)))

    def close(self) -> None:
        """Free the V8 context, after a plan still running in its worker thread (at most its timeout): a context
        closed under a running plan, or left to the interpreter's exit, crashes the process (segfault, exit 139)."""
        with self._lock:
            if not self._closed:
                self._closed = True
                self.ctx.close()
