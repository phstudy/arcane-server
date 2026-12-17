"""Daily adjustment of the server-played population (Toggles.population_growth): the generated players stay a normal
distribution around the human they follow.

Each population player has a fixed place `z` in a normal distribution (its rank by the power it was generated with:
z = the normal quantile of (rank + 0.5) / n). Its target collection power is H * (1 + SPREAD * z), at least
MIN_SHARE * H, where H is the followed human's collection power: in mode "current" (single-player) the account that
logged in last, so a new account is in the middle at once; in mode "strongest" (multiplayer) the strongest human
who logged in within RECENT_DAYS game days. The median player is as strong as H.

* Up: once per game day (the first login of the day: the "player" RPC), every player below its target grows towards
  it by at most DAILY_STEP of its own power. A followed human more than DAILY_STEP stronger than the last one
  followed (an imported account, a switch to a stronger one) is caught up with at once, at that login (`plan`), so
  its opponents are about as strong from the start. Growth takes what the client lets a hero have at its level:
  unit levels (with the rarity and gear tier that go with them), ability levels as far as the gear tier allows, the
  tier's gear pieces, a sorcerer stone and its grades (their requirements), new heroes, player levels; a player at
  the top level collects more heroes, as a top account does.
* Down: when H falls (a new or weaker account, the strongest human gone), every player above its target drops to it
  at that login: unit levels, gear (its pieces, the abilities and the sorcerer stone it allows follow), rarity, spare
  heroes (never one in a saved squad), player level. It never takes
  away what the modes that pick generated opponents need (opponent_needs.NEEDS: e.g. a Summoner Showdown squad of
  3-star, gear tier 3 characters for every season the player could enter): those heroes stay, at or above the need's
  stars and gear tier, so every mode still finds opponents when the population follows a new account.
Changes come from a per (player, day) random stream. The adjusted population is stored in the database
(population.save), so a restart keeps it.

The adjustment yields to the client: it never runs while an RPC is being answered, nor within QUIET_S (real time) of
the last one, and works one player at a time in a worker thread (`_run`). On a phone it takes seconds of CPU; run
during the login it delayed `home` past the client's RPC timeout (about 7 s), and the client went on without the
home data (no raid definitions, so its club leaderboard had no raid tabs).

The window: the adjusted population is installed when every player is done, so until then (`behind`: a catch-up or a
drop running) every population player is the old one. So the launcher's pick of an account starts it while the game
loads (`follow`, account_picker.choose), and a battle start against a population player waits for it
(`settled`, pvp.POPULATION_WAITS) instead of meeting an opponent of the old population; a waiting start does not count
as client talk (`holding`). Multiplayer: only a start the old population does not reach waits (pvp.must_wait), so a
newcomer's catch-up holds up nobody else. A catch-up takes big steps until CATCH_UP_NEAR of a player's goal (a hero straight to its
level cap and everything that level allows, the player level by a third of what it lacks).
"""

from __future__ import annotations

import asyncio
import copy
import logging
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass
from statistics import NormalDist
from typing import TYPE_CHECKING, Any

from google.protobuf import json_format

from arcane_server import clock, population
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import AFTER_RPC, ANSWERING

if TYPE_CHECKING:
    from arcane_server.gamedata import Gamedata
    from arcane_server.rpc import Session

log = logging.getLogger(__name__)

SPREAD = 0.20  # one standard deviation of the targets, as a share of H
MIN_SHARE = 0.4  # no target below this share of H
DAILY_STEP = 0.15  # at most this much stronger per day
MAX_PLAYER_LEVEL = 90
DAY_S = 86400
RECENT_DAYS = 7  # mode "strongest": humans who logged in within this many game days
MIN_UNITS = 5  # a population player never has fewer heroes
MODES = ("current", "strongest", "off")
CATCH_UP_NEAR = 0.95  # a catch-up takes big steps until this share of a player's goal (_grow_player)
QUIET_S = 3.0  # the adjustment starts / goes on only after this long (real time) without an RPC being answered


def assign_places(doc: dict[str, Any], gd: Gamedata) -> None:
    """Give every player entry its `z` (rank by collection power) if it has none (in place: generation time)."""
    entries = doc["players"]
    if not entries or all("z" in e for e in entries):
        return
    from arcane_server.collection_power import collection_power

    power = {e["player"]["id"]: collection_power(gd, population.parse_player(e)) for e in entries}
    ranked = sorted(entries, key=lambda e: (power[e["player"]["id"]], e["player"]["id"]))
    n = len(ranked)
    for rank, e in enumerate(ranked):
        e["z"] = round(NormalDist().inv_cdf((rank + 0.5) / n), 4)


def target(z: float, human_power: int) -> int:
    return int(human_power * max(MIN_SHARE, 1 + SPREAD * z))


def _unlock_rarity(rules, uid: int) -> int:
    return max(1, int((rules.unit_def(uid) or {}).get("unlockRarity", 1)))


def _grow_player(gd: Gamedata, p: pb.Player, goal: int, rng: random.Random, catch_up: bool = False) -> bool:
    """Raise p until its collection power reaches `goal` (or it is maxed). True if it changed. Far from the goal (a
    catch-up: until CATCH_UP_NEAR of it) a step levels a hero by a third of what it lacks or completes what its level
    allows, instead of a few levels or one ability / piece / stone."""
    from arcane_server.collection_power import scores_for
    from arcane_server.game import playable_units
    from arcane_server.unit_stats import MAX_RARITY, rules_for

    rules, cs = rules_for(gd), scores_for(gd)
    power = cs.player(p)
    if power >= goal:
        return False
    owned = {u.definition_id for u in p.unit_inventory}
    fresh = [int(u["id"]) for u in playable_units(gd) if int(u["id"]) not in owned]
    rng.shuffle(fresh)
    cap = min(p.level, rules.max_unit_level)

    def improvable(x: pb.Unit) -> bool:
        return x.level < cap or bool(_polish_options(rules, x))

    open_ = [x for x in p.unit_inventory if improvable(x)]  # the heroes that can still get something
    for _ in range(200_000):
        if power >= goal:
            break
        far = power < goal * (CATCH_UP_NEAR if catch_up else 0.5)  # far from the goal: bigger steps
        roll = rng.random()
        room = len(p.unit_inventory) < 10 + p.level or (not open_ and p.level >= MAX_PLAYER_LEVEL)
        if fresh and room and (not open_ or roll < 0.08):  # (at the top level a player collects every hero)
            uid = fresh.pop()
            level = max(1, cap - rng.randint(0, 8))
            p.unit_inventory.append(rules.new_unit(
                uid, rarity=max(_unlock_rarity(rules, uid), min(MAX_RARITY, 1 + level // 14)), level=level,
                gear_tier=max(1, min(population.MAX_GEAR_TIER, 1 + level // 9))))
            power += cs.unit(p.unit_inventory[-1])
            if improvable(p.unit_inventory[-1]):
                open_.append(p.unit_inventory[-1])
            continue
        if open_:
            i = rng.randrange(len(open_))
            u = open_[i]
            before = cs.unit(u)
            options = _polish_options(rules, u)
            if u.level < cap and (roll > 0.35 or not options):
                u.level = cap if far else min(cap, u.level + rng.randint(1, 3))
                u.rarity = max(u.rarity, min(MAX_RARITY, 1 + u.level // 14))
                _set_gear_tier(u, max(u.gear_tier, min(population.MAX_GEAR_TIER, 1 + u.level // 9)))
                rules.unlock_abilities(u)
            elif far:  # everything a hero of its level and gear tier can get
                _complete(rules, u, rng)
            else:  # one thing a hero of its level and gear tier can still get
                _polish(rules, u, rng)
            power += cs.unit(u) - before
            if not improvable(u):
                open_[i] = open_[-1]
                open_.pop()
            continue
        if p.level >= MAX_PLAYER_LEVEL:
            break
        # every hero is at the player's level and complete: the player levels up (far: a third of what it lacks)
        before = cs.player_level_score(p.level)
        p.level += max(1, (MAX_PLAYER_LEVEL - p.level) // 3) if far else 1
        cap = min(p.level, rules.max_unit_level)
        power += cs.player_level_score(p.level) - before
        open_ = [x for x in p.unit_inventory if improvable(x)]
    _finish(gd, p)
    return True


def _set_gear_tier(u: pb.Unit, tier: int) -> None:
    """A new gear tier starts with none of its pieces equipped (the client's gear tier progression)."""
    from arcane_server.unit_stats import GEAR_SLOTS

    if tier != u.gear_tier:
        u.gear_tier = tier
        del u.gear_slot_equipped[:]
        u.gear_slot_equipped.extend([False] * GEAR_SLOTS)


_PIECES: dict[tuple[int, int, int], int] = {}  # (id(rules), unit, gear tier) -> _tier_pieces
_FIRST_GRADES: dict[int, tuple[int, ...]] = {}  # id(rules) -> the stones no other stone upgrades to, by id


def _tier_pieces(rules, u: pb.Unit) -> int:
    """Pieces of the unit's current gear tier (its gamedata gearTiers row; none without one)."""
    from arcane_server.unit_stats import GEAR_SLOTS

    key = (id(rules), u.definition_id, u.gear_tier)
    if (n := _PIECES.get(key)) is None:
        tiers = (rules.unit_def(u.definition_id) or {}).get("gearTiers") or []
        n = min(GEAR_SLOTS, len(tiers[u.gear_tier - 1].get("slot") or [])) if 1 <= u.gear_tier <= len(tiers) else 0
        _PIECES[key] = n
    return n


def _first_grades(rules) -> tuple[int, ...]:
    if (out := _FIRST_GRADES.get(id(rules))) is None:
        upgraded = {s.next_grade for s in rules.stones.values()}
        out = _FIRST_GRADES[id(rules)] = tuple(sorted(s.id for s in rules.stones.values() if s.id not in upgraded))
    return out


def _stone_options(rules, u: pb.Unit) -> list[int]:
    """The sorcerer stones `u` could wear next by the client's requirements: a first-grade stone when it has none,
    else the next grade of its own."""
    stones = rules.stones
    if u.sorcerer_stone_id:
        nxt = stones.get(u.sorcerer_stone_id)
        options = (nxt.next_grade,) if nxt is not None and nxt.next_grade else ()
    else:
        options = _first_grades(rules)
    return [i for i in options if _stone_fits(stones[i], u)]


def _stone_fits(s, u: pb.Unit) -> bool:
    return u.level >= s.required_level and u.rarity >= s.required_rarity and u.gear_tier >= s.required_gear_tier


def _polish_options(rules, u: pb.Unit) -> list[str]:
    """What a hero can still get at its level and gear tier, as the client allows: ability levels, the current
    tier's gear pieces, a (better) sorcerer stone."""
    out = []
    if any(lv < cap for lv, cap in zip(u.ability_level, rules.ability_caps(u))):
        out.append("ability")
    if sum(1 for e in u.gear_slot_equipped[:_tier_pieces(rules, u)] if not e):
        out.append("piece")
    if _stone_options(rules, u):
        out.append("stone")
    return out


def _polish(rules, u: pb.Unit, rng: random.Random) -> None:
    kind = rng.choice(_polish_options(rules, u))
    if kind == "ability":
        caps = rules.ability_caps(u)
        i = rng.choice([i for i, lv in enumerate(u.ability_level) if lv < caps[i]])
        u.ability_level[i] += 1
    elif kind == "piece":
        i = rng.choice([i for i, e in enumerate(u.gear_slot_equipped[:_tier_pieces(rules, u)]) if not e])
        u.gear_slot_equipped[i] = True
    else:
        u.sorcerer_stone_id = rng.choice(_stone_options(rules, u))


def _complete(rules, u: pb.Unit, rng: random.Random) -> None:
    """Everything `u` can get at its level and gear tier (as `_polish` until nothing is left): every ability at its
    cap, every piece of the tier, a first-grade stone if it has none, then each next grade it meets."""
    for i, cap in enumerate(rules.ability_caps(u)):
        if i < len(u.ability_level) and u.ability_level[i] < cap:
            u.ability_level[i] = cap
    for i in range(_tier_pieces(rules, u)):
        u.gear_slot_equipped[i] = True
    while options := _stone_options(rules, u):
        u.sorcerer_stone_id = options[0] if u.sorcerer_stone_id else rng.choice(options)


def _clamp(rules, u: pb.Unit) -> None:
    """After a lowered level or gear tier: abilities at most what the gear tier allows, the stone down to a grade
    the hero still meets (or none)."""
    for i, cap in enumerate(rules.ability_caps(u)):
        if i < len(u.ability_level) and u.ability_level[i] > cap:
            u.ability_level[i] = cap
    stones, previous = rules.stones, {s.next_grade: s.id for s in rules.stones.values() if s.next_grade}
    while u.sorcerer_stone_id and not _stone_fits(stones[u.sorcerer_stone_id], u):
        u.sorcerer_stone_id = previous.get(u.sorcerer_stone_id, 0)


def _shrink_player(gd: Gamedata, p: pb.Player, goal: int, rng: random.Random) -> bool:
    """Lower p until its collection power is at most `goal` (or it is at the floor: MIN_UNITS heroes at level 1,
    player level 1; the heroes the modes need (opponent_needs.kept) kept at their stars and gear tier). True if it
    changed."""
    from arcane_server import opponent_needs
    from arcane_server.collection_power import scores_for
    from arcane_server.unit_stats import rules_for

    rules, cs = rules_for(gd), scores_for(gd)
    power = cs.player(p)
    if power <= goal:
        return False
    needed = opponent_needs.kept(gd, p)
    floor = {u.definition_id: needed.get(u.definition_id, (1, 1)) for u in p.unit_inventory}
    keep = {uid for sq in p.squad_selections for uid in sq.unit_ids} | set(needed)
    spare = [u for u in p.unit_inventory if u.definition_id not in keep]
    above = [u for u in p.unit_inventory if u.level > 1 or u.gear_tier > floor[u.definition_id][1]]
    for step in range(50000):
        if power <= goal:
            break
        if step % 16 == 0:  # the player level follows its best hero down
            top = max((u.level for u in p.unit_inventory), default=1)
            if p.level > top:
                p.level = max(top, p.level - rng.randint(1, 3))
                power = cs.player(p)
                continue
        if len(p.unit_inventory) > max(MIN_UNITS, 6 + p.level) and spare and rng.random() < 0.5:
            u = spare.pop(rng.randrange(len(spare)))
            power -= cs.unit(u)
            if u in above:
                above.remove(u)
            p.unit_inventory.remove(u)
            continue
        if above:
            i = rng.randrange(len(above))
            u = above[i]
            before = cs.unit(u)
            far = power > 2 * goal  # far from the goal: bigger steps
            stars, gear = floor[u.definition_id]
            u.level = max(1, u.level - (max(1, u.level // 4) if far else rng.randint(1, 3)))
            u.rarity = max(_unlock_rarity(rules, u.definition_id), stars, min(u.rarity, 1 + u.level // 14))
            _set_gear_tier(u, max(1, gear, min(u.gear_tier, 1 + u.level // 9)))
            _clamp(rules, u)
            power += cs.unit(u) - before
            if u.level == 1 and u.gear_tier == gear:
                above[i] = above[-1]
                above.pop()
            continue
        spells = [s for s in p.spell_inventory if s.level > 1]
        if spells:
            rng.choice(spells).level -= 1
            power = cs.player(p)
        elif p.level > 1:
            p.level -= 1
            power = cs.player(p)
        else:
            break
    for s in p.spell_inventory:
        rules.refresh_spell(s)
    _finish(gd, p)
    return True


def restore_needs(db, gd: Gamedata) -> int:
    """Startup, once per database: a population adjusted before growth kept what the modes need (no
    population.NEEDS_KEPT; its players may have lost every Summoner Showdown squad) gets back, from the population its
    seed generates, every hero of a squad the player could field then (opponent_needs.kept), at the need's stars and
    gear tier at least; the next login adjusts it again. The number of players changed."""
    doc = population.load()
    if not doc["players"] or doc.get(population.NEEDS_KEPT):
        return 0
    out, changed = {**doc, "players": list(doc["players"]), population.NEEDS_KEPT: True}, 0
    if "human_power" in doc and isinstance(doc.get("seed"), int):
        original = {e["player"]["id"]: e for e in population.generate(gd, doc["seed"])["players"]}
        for i, e in enumerate(out["players"]):
            if (o := original.get(e["player"]["id"])) is None:
                continue
            p = population.parse_player(e)
            if _restore(gd, p, population.parse_player(o)):
                out["players"][i] = {**e, "player": json_format.MessageToDict(p)}
                changed += 1
        out.pop("grown_day", None)  # the next login adjusts again (the restored heroes down to the target)
    population.save(db, out)
    population.install(out)
    return changed


def cap_spells(db, gd: Gamedata) -> int:
    """Startup, every time: a stored population drawn before spells were capped (up to level 10 before 0.16.7) gets
    every spell at its gamedata top level (UnitRules.clamp_spells), stats and collection power recomputed, and is
    stored again; the next login adjusts it again. The number of players changed (nothing is stored when none)."""
    from arcane_server.unit_stats import rules_for

    doc = population.load()
    rules = rules_for(gd)
    out, changed = {**doc, "players": list(doc["players"])}, 0
    for i, e in enumerate(out["players"]):
        p = population.parse_player(e)
        if rules.clamp_spells(p):
            _finish(gd, p)
            out["players"][i] = {**e, "player": json_format.MessageToDict(p)}
            changed += 1
    if changed:
        out.pop("grown_day", None)  # the next login adjusts again (the capped players back towards their target)
        population.save(db, out)
        population.install(out)
    return changed


def _restore(gd: Gamedata, p: pb.Player, original: pb.Player) -> bool:
    """Give `p` back the heroes `original` kept for the modes (missing ones as they were; stars / gear tier raised to
    the need's). True if it changed."""
    from arcane_server import opponent_needs
    from arcane_server.unit_stats import rules_for

    rules = rules_for(gd)
    have = {u.definition_id: u for u in p.unit_inventory}
    was = {u.definition_id: u for u in original.unit_inventory}
    moved = False
    for uid, (stars, gear) in opponent_needs.kept(gd, original).items():
        u = have.get(uid)
        if u is None:
            p.unit_inventory.append(was[uid])
            moved = True
            continue
        if u.rarity < stars:
            u.rarity = stars
            rules.unlock_abilities(u)
            moved = True
        if u.gear_tier < gear:
            u.gear_tier = gear
            moved = True
    if moved:
        _finish(gd, p)
    return moved


def _finish(gd: Gamedata, p: pb.Player) -> None:
    """Every unit's stats and power again (refresh is cheap; protobuf element objects are not kept between loops, so
    changed units cannot be tracked by object), then the collection power."""
    from arcane_server.collection_power import scores_for
    from arcane_server.unit_stats import rules_for

    rules = rules_for(gd)
    for u in p.unit_inventory:
        rules.refresh(u)
    p.collection_power = scores_for(gd).player(p)


def _start(doc: dict[str, Any], gd: Gamedata) -> dict[str, Any]:
    """A new document to adjust (`doc` is not changed), every player with its place."""
    out = {**doc, "players": list(doc["players"]), "clubs": [{**c, "members": [dict(m) for m in c["members"]]}
                                                             for c in doc["clubs"]]}
    if any("z" not in e for e in out["players"]):
        out["players"] = [copy.deepcopy(e) for e in out["players"]]
        assign_places(out, gd)
    return out


def _adjust_player(e: dict[str, Any], gd: Gamedata, seed: Any, human_power: int, day: int,
                   up: bool, catch_up: bool = False) -> tuple[dict[str, Any] | None, str]:
    """One player moved towards its target: (its new entry or None if unchanged, "grew" / "dropped" / "")."""
    p = population.parse_player(e)
    goal = target(e["z"], human_power)
    rng = random.Random(f"{seed}:adjust:{p.id}:{day}:{up}:{catch_up}")
    if p.collection_power > goal:
        moved, kind = _shrink_player(gd, p, goal, rng), "dropped"
    elif up:
        step = goal if catch_up else int(max(p.collection_power, 1) * (1 + DAILY_STEP))
        moved, kind = _grow_player(gd, p, min(goal, step), rng, catch_up), "grew"
    else:
        moved, kind = False, ""
    if not moved:
        return None, ""
    new = {**e, "player": json_format.MessageToDict(p)}
    population.conformed(gd, population.player_blob(new))  # parsed and conformed here (worker thread), not by an RPC
    return new, kind


def _finish_doc(out: dict[str, Any], human_power: int, day: int, up: bool, counts: dict[str, int]) -> dict[str, Any]:
    """Club rosters show the new levels; the adjustment's day and the followed power are noted."""
    levels = {e["player"]["id"]: int(e["player"].get("level", 0)) for e in out["players"]}
    for c in out["clubs"]:
        for m in c["members"]:
            m["level"] = levels.get(m["id"]) or m["level"]
    if up:
        out["grown_day"] = day
    out["human_power"] = human_power
    log.info("population: day %d, following %d: %d players grew, %d dropped", day, human_power,
             counts.get("grew", 0), counts.get("dropped", 0))
    return out


def adjust(doc: dict[str, Any], gd: Gamedata, human_power: int, day: int, up: bool = True,
           catch_up: bool = False) -> dict[str, Any]:
    """The population moved towards `human_power` (a new document; `doc` is not changed): players above their
    target drop to it; with `up` (the day's first adjustment) players below it grow by at most DAILY_STEP."""
    out, counts = _start(doc, gd), {}
    for i, e in enumerate(out["players"]):
        new, kind = _adjust_player(e, gd, doc.get("seed"), human_power, day, up, catch_up)
        if new is not None:
            out["players"][i] = new
            counts[kind] = counts.get(kind, 0) + 1
    return _finish_doc(out, human_power, day, up, counts)


def grow(doc: dict[str, Any], gd: Gamedata, human_power: int, day: int) -> dict[str, Any]:
    """The day's first adjustment (both ways)."""
    return adjust(doc, gd, human_power, day, up=True)


@dataclass(frozen=True)
class Step:
    up: bool  # players below their target grow (else only the ones above drop)
    catch_up: bool  # they grow to their target at once, not by DAILY_STEP


def plan(doc: dict[str, Any], h: int, day: int) -> Step | None:
    """The adjustment the population needs when it follows `h` on game day `day`, if any: the day's first one
    (both ways), or at once downwards when the followed human is weaker than the last adjustment's. A human stronger
    than a day's growth could follow (an imported account, a switch to a stronger one) is caught up with at once,
    that day or any later login: its opponents are about as strong from the start."""
    if h > followed_power(doc) * (1 + DAILY_STEP):
        return Step(up=True, catch_up=True)
    if day != doc.get("grown_day"):
        return Step(up=True, catch_up=False)
    if h < int(doc.get("human_power", 0)) * 0.95:
        return Step(up=False, catch_up=False)
    return None


def followed_power(doc: dict[str, Any]) -> int:
    """The power the population last followed; a population never adjusted follows the median it was generated
    around."""
    if doc.get("human_power"):
        return int(doc["human_power"])
    powers = sorted(int(e["player"].get("collectionPower", 0)) for e in doc["players"])
    return powers[len(powers) // 2] if powers else 0


def game_day() -> int:
    """The game day (UTC days of game time: clock.py) the growth counts."""
    return clock.now() // DAY_S


def followed(humans: dict[str, list[int]], me: str, mode: str, day: int) -> int:
    """H: the logged-in human's power ("current"), or the strongest of the last RECENT_DAYS days ("strongest")."""
    if mode == "current":
        return humans[me][0]
    return max(power for power, seen in humans.values() if seen >= day - RECENT_DAYS)


_RUNNING: list[asyncio.Task] = []  # the adjustment in progress (at most one)
_STEP: list[Step | None] = [None]  # what it does
_LAST_LOGIN: list[str] = [""]  # who logged in last (mode "current" follows them)
# RPCs being answered, when the last one ended (monotonic), RPCs held until the population follows (`settled`)
_TALK = {"active": 0, "last": 0.0, "waiting": False, "held": 0}


@contextmanager
def _answering(_session: Any):
    """ANSWERING: an RPC is being answered (the adjustment waits), until it ends however it ends."""
    _TALK["active"] += 1
    try:
        yield
    finally:
        _TALK["active"] = max(0, _TALK["active"] - 1)
        _TALK["last"] = time.monotonic()


def waiting() -> bool:
    """The running adjustment is waiting for the client to be quiet (tests)."""
    return bool(_TALK["waiting"])


async def _quiet() -> None:
    """Until no RPC is being answered and none was for QUIET_S (real time: infrastructure), or at once while an RPC
    is held until the adjustment is done (`settled`: the client is waiting for it)."""
    _TALK["waiting"] = True
    try:
        while True:
            left = QUIET_S - (time.monotonic() - _TALK["last"])
            if _TALK["held"] or (_TALK["active"] == 0 and left <= 0):
                return
            await asyncio.sleep(max(0.05, min(left, 0.5)) if QUIET_S else 0)
    finally:
        _TALK["waiting"] = False


def pending() -> asyncio.Task | None:
    """The adjustment running in the background, if any (tests await it)."""
    return next((t for t in _RUNNING if not t.done()), None)


def behind() -> bool:
    """A catch-up or a drop is running: the population does not follow the human who plays yet (until it is done,
    every player in it is still the old one). The day's ordinary growth (at most DAILY_STEP) does not count."""
    step = _STEP[0]
    return pending() is not None and step is not None and (step.catch_up or not step.up)


async def settled(timeout: float) -> bool:
    """Wait (at most `timeout` s, real time: the client's RPC timeout) until the population follows the human who
    plays (`behind`): what a battle start against a population player does first, so no opponent comes from the old
    population. The waiting RPC does not count as client talk, so the adjustment goes on meanwhile (`_quiet`).
    False: still behind after `timeout`."""
    if not behind():
        return True
    end = time.monotonic() + timeout
    with holding():
        while behind():
            left = end - time.monotonic()
            if left <= 0:
                log.info("population: still adjusting after %.0f s", timeout)
                return False
            await asyncio.wait({pending()}, timeout=left)
    return True


@contextmanager
def holding():
    """An RPC held until the population follows (`settled`, matchmaking.search): it does not count as client talk
    while it waits, so the adjustment goes on (`_quiet`)."""
    _TALK["held"] += 1
    _TALK["active"] = max(0, _TALK["active"] - 1)
    try:
        yield
    finally:
        _TALK["held"] -= 1
        _TALK["active"] += 1


def cancel() -> None:
    """At shutdown: drop a running adjustment (nothing was stored; the next start's first login redoes it)."""
    if (task := pending()) is not None:
        task.cancel()


async def _run(game, doc: dict[str, Any], h: int, day: int, up: bool, catch_up: bool = False) -> None:
    """Adjust one player at a time in a worker thread, each only when the client is quiet (`_quiet`: never while an
    RPC is being answered), then store and install the result, keeping the humans noted meanwhile; then look again
    (a login during the run may want another)."""
    try:
        out, counts = _start(doc, game.gamedata), {}
        for i, e in enumerate(out["players"]):
            await _quiet()
            new, kind = await asyncio.to_thread(_adjust_player, e, game.gamedata, doc.get("seed"), h, day, up,
                                                catch_up)
            if new is not None:
                out["players"][i] = new
                counts[kind] = counts.get(kind, 0) + 1
        new_doc = _finish_doc(out, h, day, up, counts)
        new_doc["humans"] = population.load().get("humans", doc.get("humans", {}))
        population.save(game.db, new_doc)
        population.install(new_doc)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("population: adjustment failed")
        return
    _RUNNING.clear()
    _consider(game)


def _consider(game) -> None:
    """Start the adjustment the stored population needs now, if any and none is running: the day's first one (both
    ways), or at once downwards when the followed human is weaker than the last adjustment's."""
    mode = game.settings.toggles.population_growth
    doc = population.load()
    if pending() is not None or mode == "off" or not doc["players"] or not isinstance(doc.get("seed"), int):
        return
    day = game_day()
    humans = doc.get("humans", {})
    me = _LAST_LOGIN[0]
    if me not in humans:
        return
    h = followed(humans, me, mode, day)
    if (step := plan(doc, h, day)) is None:
        return
    _STEP[0] = step
    _RUNNING[:] = [asyncio.get_running_loop().create_task(_run(game, doc, h, day, step.up, step.catch_up))]


def after_rpc(session: Session, rpc_name: str) -> None:
    """On a login: follow the human (`follow`)."""
    if rpc_name == "player":
        follow(session.game, session.public_id, session.player)


def follow(game, public_id: str, player: pb.Player) -> None:
    """The human `player` plays now (a login, or the offline launcher's pick before the game starts:
    account_picker.choose, so a catch-up starts while the game loads): note them, then adjust if needed (`_consider`).
    The adjustment runs in the background: the caller answers at once, the change shows from the next request after
    it is done (battle starts wait for it: `settled`)."""
    if game.settings.toggles.population_growth == "off":
        return
    doc = population.load()
    if not doc["players"] or not isinstance(doc.get("seed"), int):
        return
    from arcane_server.collection_power import collection_power

    day = game_day()
    power = collection_power(game.gamedata, player)
    humans = {pid: v for pid, v in doc.get("humans", {}).items() if v[1] >= day - RECENT_DAYS}
    noted = humans.get(public_id)
    humans[public_id] = [power, day]
    _LAST_LOGIN[0] = public_id
    if noted is None or noted[1] != day or abs(noted[0] - power) > noted[0] * 0.01:
        doc = {**doc, "humans": humans}
        population.save(game.db, doc)
        population.install(doc)
    _consider(game)


AFTER_RPC.append(after_rpc)
ANSWERING.append(_answering)
