"""Quick-entry scenarios: put an account straight into a state worth checking (a raid won with its chest waiting, an
expedition treasure room ready, ...), so a check on a device or in the web client needs no playthrough. Full
from-the-start runs still matter, just not for every check.

SCENARIOS is the one list. Each Scenario is a function that puts the chosen account into the state (it also makes the
account able to get there: past the tutorial, the feature's player level, a club), plus `lands`: where the client
then goes to see it. A spec names one: `<name>[:<param>=<value>,...]`, e.g. `raid-reward:raid=jafar,tier=6`.

Three ways in, all through `apply` (off unless configured; never on the multiplayer profile, other people play there):
* `ARCANE_SCENARIO=<spec>` (Settings.scenario): applied once per server process, at the first login after startup, to
  the account that logs in (with the offline account picker: the account picked before Start).
* `ARCANE_SCENARIO_ROUTE=1` (Settings.scenario_route; loopback ARCANE_HOST only): HTTP on the game server, for the web
  client's test scripts against a temporary local server and for scripts:
    GET  /scenarios                 [{"name", "doc", "lands", "params": {name: doc}}]
    POST /scenarios/apply           {"scenario": spec, "player": public id | "anon_id": the device id it logs in
                                    with} -> {"applied": what was done, "lands": ..., "player": public id};
                                    400 {"error"} for a bad spec, an unknown account or a state it cannot reach.
  Apply before the client opens the screen (a running client keeps what it loaded); the account need not be offline.
* tests: `apply(game, public_id, spec)`.

Startup refuses (config.settings_problems -> `problems`) an unknown scenario or parameter, a bad value, and either
setting on the multiplayer profile. tests/test_scenarios.py applies every scenario to a fresh account.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from aiohttp import web

if TYPE_CHECKING:
    from arcane_server.config import Settings
    from arcane_server.game import Game
    from arcane_server.proto import serverproto_pb2 as pb

log = logging.getLogger(__name__)


class ScenarioError(Exception):
    """The scenario cannot be applied as asked (a bad spec, or a state the account cannot reach)."""


@dataclass(frozen=True)
class Param:
    doc: str
    parse: Callable[[str], Any]  # raises ValueError with a message saying what is accepted
    default: Callable[[dict[str, Any]], Any] | None = None  # from the params parsed before it; None: required


@dataclass(frozen=True)
class Scenario:
    name: str
    doc: str
    lands: str  # where the client goes to see it
    apply: Callable[["Game", str, dict[str, Any]], str]  # (game, public id, params) -> what was done
    params: dict[str, Param] = field(default_factory=dict)
    check: Callable[[dict[str, Any]], str | None] = lambda _p: None  # cross-param rules: error text or None


# --- what a scenario may need first ---------------------------------------------------------------------------------

def _player(game: Game, public_id: str, feature: str | None = None) -> pb.Player:
    """The account's player, past the tutorial and at least at `feature`'s unlock level (gamedata lockableFeatures),
    as the admin's level change does it (the next load unlocks what the level opens)."""
    from arcane_server import news, tutorial

    p = game.player(public_id)
    if not tutorial.onboarded(game, public_id):
        tutorial.skip_player(game, public_id, p)
    if feature is not None and p.level < (need := news.feature_levels(game).get(feature, 1)):
        p.level = need
    game.save(public_id)
    return game.player(public_id)


def _club(game: Game, player: pb.Player) -> str:
    """The account's club; a new one it leads when it has none."""
    from arcane_server.handlers import clubs
    from arcane_server.proto import serverproto_pb2 as pb

    m = clubs.membership(game, player.id)
    if m is not None:
        return m.club_id
    club = clubs.found_club(game, player, f"Scenario {player.id}"[:30],
                            pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY), clubs.now_s())
    game.save(player.id)
    return club.id


# --- parameters -----------------------------------------------------------------------------------------------------

def _raid_ids() -> dict[str, int]:
    from arcane_server.handlers import raids

    return {"ursula": raids.URSULA, "titans": raids.TITANS, "jafar": raids.JAFAR}


def _parse_raid(v: str) -> int:
    ids = _raid_ids()
    if v not in ids:
        raise ValueError(f"must be one of {', '.join(ids)}, not {v!r}")
    return ids[v]


def _parse_int(lo: int, hi: int) -> Callable[[str], int]:
    def parse(v: str) -> int:
        if not v.isdigit() or not lo <= int(v) <= hi:
            raise ValueError(f"must be a whole number {lo}..{hi}, not {v!r}")
        return int(v)
    return parse


def _tiers(raid_id: int) -> int:
    from arcane_server.handlers import raids

    return raids.RAIDS[raid_id].tiers


def _expedition_params() -> dict[str, Param]:
    from arcane_server.handlers import expeditions

    return {"difficulty": Param(f"1-based expedition tier, 1..{len(expeditions.TIERS)}; default 1",
                                _parse_int(1, len(expeditions.TIERS)), lambda _p: 1),
            "floor": Param(f"1-based floor, 1..{expeditions.NUM_FLOORS}; default 1",
                           _parse_int(1, expeditions.NUM_FLOORS), lambda _p: 1)}


# --- the scenarios --------------------------------------------------------------------------------------------------

def _raid_reward(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import raids

    club_id = _club(game, _player(game, public_id, "RAIDS"))
    info = raids.RAIDS[p["raid"]]
    for _ in range(p["chests"]):
        raids.record_win(game, club_id, info, p["tier"] - 1, public_id, raids.now_s())
    return f"{info.key} raid tier {p['tier']} won {p['chests']}x by club {club_id}"


def _check_raid_reward(p: dict[str, Any]) -> str | None:
    n = _tiers(p["raid"])
    return None if 1 <= p["tier"] <= n else f"tier must be 1..{n} for this raid (the last one is heroic), not {p['tier']}"


def _raid_in_progress(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import raids

    club_id = _club(game, _player(game, public_id, "RAIDS"))
    info = raids.RAIDS[p["raid"]]
    try:
        raids.start_in_progress(game, club_id, info, p["tier"] - 1, raids.now_s(), p["health"] / 100, p["defeated"])
    except ValueError as e:
        raise ScenarioError(str(e)) from None
    hit = ""
    if p["members_hit"]:
        st = raids.load_state(game, club_id, info.id)
        target = p["target"] - 1 if p["target"] else None
        raids.member_damage(game, club_id, info, st, p["members_hit"] / 100, random.Random(0), raids.now_s(), target=target)
        raids.save_state(game, club_id, info.id, st)
        hit = f", then the other members removed {p['members_hit']}% of the overall health"
    fielded = _raid_squad(game, public_id, info.spec(p["tier"] - 1).battle_restriction, p["squad"]) if p["squad"] else ""
    return (f"{info.key} raid tier {p['tier']} in progress in club {club_id}: bosses at {p['health']}%, "
            f"{p['defeated']} defeated{hit}{fielded}")


def _raid_squad(game: Game, public_id: str, restriction_id: int, level: int) -> str:
    """The account's five strongest units raised to the restriction's stars and gear tier and to `level` (never
    lowered), so the tier's BATTLE fights with them."""
    from arcane_server.accounts import SQUAD_SIZE
    from arcane_server.battle_restrictions import pick_squad
    from arcane_server.unit_stats import rules_for

    player = game.player(public_id)
    uf = (game.gamedata.by_id("battleRestriction").get(restriction_id) or {}).get("unitFilter") or {}
    rules = rules_for(game.gamedata)
    best = sorted(player.unit_inventory, key=lambda u: (-u.power_rating, u.definition_id))[:SQUAD_SIZE]
    if len(best) < SQUAD_SIZE:
        raise ScenarioError(f"the account owns {len(best)} units, a raid squad needs {SQUAD_SIZE}")
    for u in best:
        _raise_unit(rules, u, rarity=int(uf.get("rarity", 0)), level=max(level, int(uf.get("level", 0))),
                    gear_tier=int(uf.get("gearTier", 0)))
    if pick_squad(game.gamedata, restriction_id, list(player.unit_inventory)) is None:
        raise ScenarioError("the raised units still do not meet the tier's requirements")
    game.save(public_id)
    return f"; squad {[u.definition_id for u in best]} raised to its requirements, level {level} at least"


def _expedition_floor_chest(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import expeditions

    player = _player(game, public_id, "EXPEDITIONS")
    club_id = _club(game, player)
    expeditions.scenario_floor_chest(game, club_id, player, p["difficulty"] - 1, p["floor"] - 1, expeditions._now())
    game.save(public_id)
    return f"expedition tier {p['difficulty']}: floor {p['floor']}'s boss defeated in club {club_id}"


def _expedition_treasure_room(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import expeditions

    player = _player(game, public_id, "EXPEDITIONS")
    club_id = _club(game, player)
    try:
        room = expeditions.scenario_treasure_room(game, club_id, player, p["difficulty"] - 1, p["floor"] - 1,
                                                  expeditions._now(), p["spent"])
    except ValueError as e:
        raise ScenarioError(str(e)) from None
    game.save(public_id)
    return f"expedition tier {p['difficulty']}: floor {p['floor']} treasure room {room} reached in club {club_id}"


def _expedition_members(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import clubs, expeditions

    player = _player(game, public_id, "EXPEDITIONS")
    club_id = _club(game, player)
    if not clubs.server_played_members(game, club_id):  # a club of its own: the first members an open club recruits
        clubs._simulate_recruitment(game, clubs.load_club(game, club_id), clubs.now_s())
    members = len(clubs.server_played_members(game, club_id))
    if not members:
        raise ScenarioError("the club has no server-played members (server_played_club_members is off, or the club "
                            "is not open)")
    won = expeditions.scenario_members_progress(game, club_id, player, p["difficulty"] - 1, p["floor"] - 1, p["hours"],
                                                expeditions._now())
    game.save(public_id)
    return (f"expedition tier {p['difficulty']} in club {club_id}: its {members} server-played members played floor "
            f"{p['floor']} for {p['hours']} hours and won {won} battles there")


def _unit_star_up(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.inventory import grant_item, item_count
    from arcane_server.unit_stats import MAX_RARITY, rules_for

    player = _player(game, public_id)
    rules = rules_for(game.gamedata)
    table = rules.promotion_table
    recipes = table["rarityLevelRecipe"]
    top = min(MAX_RARITY, len(recipes) - 1)
    owned = {u.definition_id: u for u in player.unit_inventory}
    if p["unit"]:
        unit = owned.get(p["unit"])
        if unit is None:
            raise ScenarioError(f"the account does not own unit {p['unit']}")
    else:  # the strongest one that can still go up
        unit = max((u for u in owned.values() if u.rarity < top), key=lambda u: u.power_rating, default=None)
        if unit is None:
            raise ScenarioError("every unit the account owns is at its top rarity")
    if unit.rarity >= top:
        raise ScenarioError(f"unit {unit.definition_id} is at its top rarity")
    r = recipes[unit.rarity + 1]
    material = int(rules.unit_def(unit.definition_id)["promotionMaterial"])
    for item, need in ((material, int(r["promotionMaterialCount"])), (int(table["promotionCurrencyItem"]),
                                                                       int(r["currencyCost"]))):
        if (short := need - item_count(player, item)) > 0:
            grant_item(player, item, short)
    game.save(public_id)
    return f"unit {unit.definition_id} can be promoted to rarity {unit.rarity + 1}"


def _parse_units(v: str) -> tuple[str, ...]:
    from arcane_server.accounts import SQUAD_SIZE

    names = tuple(n.strip().lower() for n in v.split("+"))
    if not all(n and n.replace("_", "").isalnum() for n in names) or len(names) > SQUAD_SIZE:
        raise ValueError(f"must be 1..{SQUAD_SIZE} unit names joined by + (e.g. horned_king+mickey_mouse)")
    return names


def _parse_spells(v: str) -> tuple[str, ...]:
    from arcane_server.accounts import SQUAD_SPELLS

    names = tuple(n.strip().lower() for n in v.split("+"))
    if not all(n and n.replace("_", "").isalnum() for n in names) or len(names) > SQUAD_SPELLS:
        raise ValueError(f"must be 1..{SQUAD_SPELLS} spell names joined by + (e.g. clock_tower)")
    return names


def _campaign_squad(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.accounts import GM_CAMPAIGN, SQUAD_SIZE, SQUAD_SPELLS
    from arcane_server.bonus_loot import GRAND_CAMPAIGN
    from arcane_server.game import playable_spells, playable_units
    from arcane_server.proto import serverproto_pb2 as pb
    from arcane_server.unit_stats import rules_for

    player = _player(game, public_id)
    gd = game.gamedata
    by_name = {u["battlePrefab"].split("/")[0].removeprefix("unit_"): int(u["id"]) for u in playable_units(gd)
               if u.get("battlePrefab")}
    if unknown := [n for n in p["units"] if n not in by_name]:
        raise ScenarioError(f"no playable unit {', '.join(unknown)} (names as their battle bundles: unit_<name>)")
    spell_by_name = {s["prefab"].split("/")[0].removeprefix("spell_"): int(s["id"]) for s in playable_spells(gd)
                     if s.get("prefab")}
    if unknown := [n for n in p["spells"] if n not in spell_by_name]:
        raise ScenarioError(f"no playable spell {', '.join(unknown)} (names as their bundles: spell_<name>)")
    owned = {u.definition_id for u in player.unit_inventory}
    granted = [n for n in p["units"] if by_name[n] not in owned]
    rules = rules_for(gd)
    for n in granted:
        player.unit_inventory.append(rules.new_unit(by_name[n], gear_tier=p["gear"]))
    named_ids = {by_name[n] for n in p["units"]}
    for u in player.unit_inventory:  # the named units: at least the gear tier, each ability at the top level it allows
        if u.definition_id in named_ids:
            _raise_unit(rules, u, gear_tier=p["gear"])
    named = [by_name[n] for n in p["units"]]
    others = [u.definition_id for u in sorted(player.unit_inventory, key=lambda u: (-u.power_rating, u.definition_id))
              if u.definition_id not in named]
    units = (named + others)[:SQUAD_SIZE]
    owned_spells = {s.definition_id for s in player.spell_inventory}
    for n in p["spells"]:  # the named spells the account lacks, at level 1
        if spell_by_name[n] not in owned_spells:
            player.spell_inventory.append(rules.refresh_spell(pb.Spell(definition_id=spell_by_name[n], level=1)))
    named_spells = [spell_by_name[n] for n in p["spells"]]
    spells = (named_spells + [s.definition_id for s in sorted(player.spell_inventory,
                                                              key=lambda s: (-s.power_rating, s.definition_id))
                              if s.definition_id not in named_spells])[:SQUAD_SPELLS]
    sel = next((s for s in player.squad_selections if (s.game_mode, s.slot) == (GM_CAMPAIGN, GRAND_CAMPAIGN)), None)
    if sel is None:
        sel = player.squad_selections.add(game_mode=GM_CAMPAIGN, slot=GRAND_CAMPAIGN)
    sel.unit_ids[:] = units
    sel.spell_ids[:] = spells
    sel.leader_unit_id = units[0]
    game.save(public_id)
    return f"grand campaign squad {units}, spells {spells} (gear tier {p['gear']} at least; granted: {', '.join(granted) or 'none'})"



def _raise_unit(rules: Any, u: pb.Unit, rarity: int = 0, level: int = 0, gear_tier: int = 0) -> None:
    """`u` at least at these stars / level / gear tier (a higher tier starts with nothing equipped), each ability at
    the top level its new state allows (what an ability does grows with its level)."""
    if gear_tier > u.gear_tier:
        u.gear_tier = gear_tier
        u.gear_slot_equipped[:] = [False] * len(u.gear_slot_equipped)
    u.rarity, u.level = max(u.rarity, rarity), max(u.level, level)
    rules.unlock_abilities(u)
    udef = rules.unit_def(u.definition_id)
    for aid, a in zip(rules.ability_ids(udef), udef["abilities"]):
        top = sum(1 for lv in a.get("levels") or () if rules.meets(u, lv.get("requirements")))
        u.ability_level[aid] = max(u.ability_level[aid], top)
    rules.refresh(u)


def _parse_unit(v: str) -> str:
    names = _parse_units(v)
    if len(names) != 1:
        raise ValueError("must be one unit name (e.g. ariel)")
    return names[0]


def _unit_view(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.game import playable_units
    from arcane_server.unit_stats import rules_for

    player = _player(game, public_id)
    by_name = {u["battlePrefab"].split("/")[0].removeprefix("unit_"): int(u["id"]) for u in playable_units(game.gamedata)
               if u.get("battlePrefab")}
    uid = by_name.get(p["unit"])
    if uid is None:
        raise ScenarioError(f"no playable unit {p['unit']} (names as their battle bundles: unit_<name>)")
    rules = rules_for(game.gamedata)
    old = next((i for i, u in enumerate(player.unit_inventory) if u.definition_id == uid), None)
    rarity = player.unit_inventory[old].rarity if old is not None else None
    unit = rules.new_unit(uid, rarity=rarity, level=p["level"], gear_tier=p["tier"])
    if old is None:
        player.unit_inventory.append(unit)
    else:
        player.unit_inventory[old].CopyFrom(unit)
    game.save(public_id)
    return f"unit {p['unit']} ({uid}) at level {p['level']}, gear tier {p['tier']}, nothing equipped"

def _benefits(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server import clock
    from arcane_server.handlers import passport
    from arcane_server.inventory import grant_item, item_count

    player = _player(game, public_id, "PASSPORT_SEASON")
    now = clock.now()
    player.vip_expire_timestamp = max(player.vip_expire_timestamp, now + p["vip_days"] * 86_400)
    # the season's run started first (a new run takes the previous run's passes away)
    run = SimpleNamespace(game=game, public_id=public_id, player=player, save=lambda: game.save(public_id))
    season = passport._current(run, now)[0].season
    item = season.platinum_item if p["pass"] == "platinum" else season.passport_item
    if item and not item_count(player, item):
        grant_item(player, item, 1)
    player.are_active_benefits_visible = True
    game.save(public_id)
    return f"VIP for {p['vip_days']} days, the {p['pass']} pass of season {season.id}"


def _passport_tier(game: Game, public_id: str, p: dict[str, Any]) -> str:
    """The season running now at one XP short of a tier, every tier below it paid (no backlog popup)."""
    from arcane_server import clock
    from arcane_server.handlers import passport
    from arcane_server.inventory import consume_item, grant_item, item_count

    player = _player(game, public_id, "PASSPORT_SEASON")
    run = SimpleNamespace(game=game, public_id=public_id, player=player, save=lambda: game.save(public_id))
    slot, state = passport._current(run, clock.now())
    season, cat = slot.season, passport.catalog(game)
    tier = p["tier"] or next((t for t in range(2, len(season.rewards)) if not season.rewards[t][0]), 2)
    if not 2 <= tier < len(season.rewards):
        raise ScenarioError(f"season {season.id} has tiers 2..{len(season.rewards) - 1}, not {tier}")
    xp = cat.xp_required[tier] - 1
    if have := item_count(player, season.xp_item):
        consume_item(player, season.xp_item, have)
    grant_item(player, season.xp_item, xp)
    for key in ("rewarded", "rewarded_gold", "rewarded_platinum"):
        state[key] = tier - 1
    passport._store(game, public_id, state)
    game.save(public_id)
    free = "no free reward" if not season.rewards[tier][0] else "a free reward"
    return f"season {season.id}: {xp} passholder XP, one short of tier {tier} ({free})"


def _club_war_registration(game: Game, public_id: str, p: dict[str, Any]) -> str:
    """The account's club in a fresh war's REGISTRATION phase (started a minute ago), nobody registered: the original's
    schedule state (a war from Monday / Thursday 10:00 Pacific), reached on either profile."""
    from arcane_server.handlers import club_war

    player = _player(game, public_id, "CLUB_WAR")
    club_id = _club(game, player)
    now = club_war.now_s()
    d = club_war.war_def(game)
    total = club_war.phases(d)[1][-1]  # the phases' offsets end with the war's length
    from arcane_server.rpc import RpcError

    try:
        st = club_war._new_war(game, club_id, now, 0, [])
    except RpcError as e:  # a war needs another club (a server with its population, or other players' clubs)
        raise ScenarioError(f"no club war: {e}") from e
    start = now - 60
    st.update(start=start, until=start + total, round=0, planned=False, matched=False, defenses={},
              registered={str(t): [] for t in st["teams"].values()}, last_tick=now, last_sim=now)
    club_war._save(game, club_id, st)
    return f"club {club_id}: a war in its registration phase, nobody registered"


def _parse_pass(v: str) -> str:
    if v not in ("gold", "platinum"):
        raise ValueError(f"must be gold or platinum, not {v!r}")
    return v


def _player_level(game: Game, public_id: str, p: dict[str, Any]) -> str:
    player = _player(game, public_id)
    if player.level < p["level"]:
        player.level = p["level"]
        game.save(public_id)
    return f"player level {game.player(public_id).level}"


def _level_home_club(game: Game, public_id: str, p: dict[str, Any]) -> str:
    # the club first: joining one unlocks the club's guides, which level-home then marks seen
    club = _club(game, _player(game, public_id))
    game.save(public_id)
    return f"{_level_home(game, public_id, p)}, leading club {club}"


def _level_home(game: Game, public_id: str, p: dict[str, Any]) -> str:
    """player-level, then as an account that played up to it (_settle)."""
    _player_level(game, public_id, p)
    _settle(game, public_id)
    return f"player level {game.player(public_id).level}, guides seen, today's login taken"


def _settle(game: Game, public_id: str) -> None:
    """The account as one that played up to its state: every guide its state unlocks seen (completed, as the
    client's dismiss_contextual_message does at a group's end) and today's login calendar day taken (marked claimed,
    as the claim does; its reward not granted), so the next load lands on the plain home screen."""
    from arcane_server import clock, tutorial
    from arcane_server.handlers.home import roll_daily_login

    player = game.player(public_id)
    st = tutorial.state(game, public_id)
    if st is not None:
        for _ in range(5):  # completing a group can unlock the next
            tutorial.evaluate(game.gamedata, player, st)
            shown = list(player.unlocked_contextual_message_group_ids)
            if not shown:
                break
            for gid in shown:
                tutorial._remove_group(player, gid)
                st.completed.add(gid)
        tutorial.save_state(game, public_id, st)
    now = clock.now()
    roll_daily_login(player, now)
    d = player.daily_login_status
    if not d.today_claimed:
        d.today_claimed = True
        d.days_claimed_this_month += 1
        d.today_bonus_eligibility_timestamp = now
    game.save(public_id)


def _parse_tower_kind(v: str) -> str:
    if v not in ("event", "endurance"):
        raise ValueError("event (the tower event running now) or endurance (the Towers of Endurance, as a VIP)")
    return v


def _tower_auto_complete(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import events

    player = _player(game, public_id, "TOWER")
    session = SimpleNamespace(game=game, public_id=public_id, player=player, save=lambda: game.save(public_id))
    try:
        return events.scenario_tower_auto_complete(session, events._now(), p["tower"])
    except ValueError as e:
        raise ScenarioError(str(e)) from None


def _tower_restart(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import events

    player = _player(game, public_id, "TOWER")
    session = SimpleNamespace(game=game, public_id=public_id, player=player, save=lambda: game.save(public_id))
    try:
        return events.scenario_tower_restart(session, events._now())
    except ValueError as e:
        raise ScenarioError(str(e)) from None


def _parse_pack_kind(v: str) -> str:
    if v not in ("pvp", "social"):
        raise ValueError("pvp (the Arena Pack) or social (the Friendly Brawls reward)")
    return v


def _arena_pack(game: Game, public_id: str, p: dict[str, Any]) -> str:
    from arcane_server.handlers import arena_pack

    player = _player(game, public_id, "PVP" if p["kind"] == "pvp" else "SOCIAL_PVP")
    session = SimpleNamespace(game=game, public_id=public_id, player=player, save=lambda: game.save(public_id),
                              pending_dynamic=[])
    return arena_pack.scenario_progress(session, p["kind"], p["stars"])


def _parse_offer(v: str) -> str:
    from arcane_server.handlers import special_offers

    keys = {o.key for o in special_offers.offers() if o.limit}
    if v not in keys:
        raise ValueError(f"a limited special offer's key (content/store/special_offers.json); got {v!r}")
    return v


def _special_offer_sold_out(game: Game, public_id: str, p: dict[str, Any]) -> str:
    """The offer's current appearance bought up to its limit (as many purchases recorded as the limit allows)."""
    from arcane_server import clock
    from arcane_server.handlers import special_offers as so
    from arcane_server.handlers.inbox_store import _load_state, _save_state

    _player(game, public_id)
    toggles, now = game.settings.toggles, clock.now()
    on_sale = [a for a in so.active(now, toggles) if a.offer.limit]
    a = next((a for a in on_sale if a.offer.key == p["offer"]), None) if p.get("offer") else on_sale[0]
    if a is None:
        stride = toggles.special_offer_duration_s // toggles.special_offer_slots
        n = next(n for n in range(so.current_index(now, toggles) + 1, 10**7)
                 if so.offers()[n % len(so.offers())].key == p["offer"])
        raise ScenarioError(f"{p['offer']} is not on sale now; its next run starts at game time "
                            f"{so.EPOCH + n * stride} (a dev server started with ARCANE_GAME_EPOCH there has it)")
    state = _load_state(game, public_id)
    state.setdefault(so.STATE_KEY, {})[str(a.n)] = a.offer.limit
    _save_state(game, public_id, state)
    return f"special offer {a.offer.key} ({a.offer.item.id}) bought {a.offer.limit} / {a.offer.limit}, on sale until {a.end}"


def _inbox_claimed_mail(game: Game, public_id: str, p: dict[str, Any]) -> str:
    """Reward mail as the inbox holds it after play: `claimed` gift mails already claimed, one still to claim, one
    whose attachment is zero and one announcement without attachments (ids `scenario-inbox:...`, sent once)."""
    from arcane_server.handlers import inbox_store as ib
    from arcane_server.proto import serverproto_pb2 as pb

    _player(game, public_id)
    _settle(game, public_id)
    gift, gold = ("CSR_GIFT_SUBJECT", "CSR_GIFT_BODY"), ib.GOLD
    mails = [(f"scenario-inbox:claimed:{i}", gift, [(gold, 1000 * (i + 1))], pb.CLAIMED_af10)
             for i in range(p["claimed"])]
    mails += [("scenario-inbox:to-claim", gift, [(gold, 500)], pb.UNREAD),
              ("scenario-inbox:zero", gift, [(gold, 0)], pb.UNREAD),
              ("scenario-inbox:news", ("CSR_INCONVENIENCE_SUBJECT", "CSR_INCONVENIENCE_BODY"), [], pb.UNREAD)]
    for mid, (subject, body), atts, status in mails:
        ib.send_inbox_message(game, public_id, subject_key=subject, body_key=body, attachments=atts, message_id=mid)
        ib._set_status(game, public_id, mid, status)
    return f"inbox: {p['claimed']} claimed gift mails, 1 to claim, 1 with a zero attachment, 1 announcement"


SCENARIOS: dict[str, Scenario] = {s.name: s for s in (
    Scenario(
        "raid-reward",
        "a raid just won by the account's club (raids._finish: chest, mail, chat line, victory points)",
        "Home > Club adventures > the raid's card: the raid complete cinematic (Ursula, Genie Jafar), then the chest "
        "(\"To Open\" 1 / n with several)",
        _raid_reward,
        {"raid": Param("ursula | titans | jafar", _parse_raid),
         "tier": Param("1-based tier as the game shows it; default the last (heroic)", _parse_int(1, 9),
                       lambda p: _tiers(p["raid"])),
         "chests": Param("how many won attempts (chests) wait; default 1", _parse_int(1, 5), lambda _p: 1)},
        _check_raid_reward),
    Scenario(
        "raid-in-progress",
        "a raid started by the account's club and under way: the bosses at a health, the first ones defeated",
        "Home > Club adventures > the raid's card: the raid summary in progress (BATTLE; the Titans' four cards with "
        "their health, the defeated ones in their defeated frame)",
        _raid_in_progress,
        {"raid": Param("ursula | titans | jafar", _parse_raid),
         "tier": Param("1-based tier as the game shows it; default 1", _parse_int(1, 9), lambda _p: 1),
         "health": Param("every living boss's health in percent, 1..100; default 100", _parse_int(1, 100),
                         lambda _p: 100),
         "defeated": Param("how many are already defeated: the Titans' battles in battle index order (Pyros, Hydros, "
                           "Stratos, Lythos), a sequential raid's encounters in order; fewer than all; default 0",
                           _parse_int(0, 9), lambda _p: 0),
         "squad": Param("a unit level: the account's five strongest units raised to the tier's stars and gear tier "
                        "and to this level (BATTLE then fights; their effects land on the bosses); default 0, units "
                        "untouched", _parse_int(0, 100), lambda _p: 0),
         "members_hit": Param("percent of the overall raid health the other (server-played) members then remove, "
                              "through the server's own damage (it stops at 1% overall); default 0",
                              _parse_int(0, 99), lambda _p: 0),
         "target": Param("the club's flagged battle the members hit first, 1-based (Titans: 1 Pyros .. 4 Lythos); "
                         "default 0, none (they pick at random)", _parse_int(0, 9), lambda _p: 0)},
        _check_raid_reward),
    Scenario(
        "expedition-floor-chest",
        "the club's expedition of this season at the tier, the floors before cleared, the floor's boss just defeated "
        "by the account: its floor chest waits",
        "Home > Club adventures > Club Expedition: the floor select screen opens the chest (\"FLOOR n COMPLETE\")",
        _expedition_floor_chest, _expedition_params()),
    Scenario(
        "expedition-treasure-room",
        "the club's expedition of this season at the tier, the floors before cleared, the rooms on the way from the "
        "floor's entrance to its nearest treasure room done: that room's chest waits to be opened; `spent`: the "
        "account's strongest units already used in the expedition today",
        "Home > Club adventures > Club Expedition > ENTER FLOOR n: the treasure room on the board (tap it to open); a "
        "battle room's squad select lists the spent units with their cooldown",
        _expedition_treasure_room,
        {**_expedition_params(), "spent": Param("how many of the account's strongest units were used in the "
                                                "expedition today; default 0", _parse_int(0, 500), lambda _p: 0)}),
    Scenario(
        "expedition-members",
        "the club's expedition of this season at the tier, the floors before cleared, started `hours` ago and played "
        "since by the club's server-played members (an own club first gets the members an open club recruits): the "
        "rooms they won, the boss they brought down (never below 10%), their XP on the leaderboards",
        "Home > Club adventures > Club Expedition > ENTER FLOOR n: completed rooms on the board; a won battle room's "
        "battles name the member who won them; LEADERBOARD lists the members' XP",
        _expedition_members,
        {**_expedition_params(), "hours": Param("how long the expedition has run, in game hours; default 24",
                                                _parse_int(1, 14 * 24), lambda _p: 24)}),
    Scenario(
        "unit-star-up",
        "the character tokens and gold for one more star of a unit (default: the strongest that can still go up)",
        "Home > Collection > the unit: PROMOTE",
        _unit_star_up,
        {"unit": Param("unit definition id; default the strongest unit below its top rarity",
                       _parse_int(1, 2**63 - 1), lambda _p: 0)}),
    Scenario(
        "campaign-squad",
        "the grand campaign's squad: the named units first (granted at level 1 when the account lacks them; at least at "
        "the gear tier, each ability at the top level the tier allows: what an ability does grows with its level), its "
        "strongest other units after them, the named spells (granted at level 1 when the account lacks them), then its "
        "strongest other spells, two in all; the account past the tutorial",
        "Home > Battle > Adventures > Grand Campaign > a node (1-A) > BATTLE: the squad select shows that squad, "
        "BATTLE plays the battle",
        _campaign_squad,
        {"units": Param("unit names as their battle bundles name them (unit_<name>), joined by +, e.g. "
                        "horned_king+mickey_mouse", _parse_units),
         "gear": Param("the gear tier the granted units get (1-10; default 1)", _parse_int(1, 10), lambda _p: 1),
         "spells": Param("spell names as their bundles name them (spell_<name>), joined by +, e.g. clock_tower; default "
                         "none named", _parse_spells, lambda _p: ())}),
    Scenario(
        "benefits",
        "the account VIP for some days and holding the passholder pass of the season running now (shown to others)",
        "Home > the player's avatar: the profile's VIP and passholder badges with their time left",
        _benefits,
        {"vip_days": Param("days of VIP from now, 1..60; default 7", _parse_int(1, 60), lambda _p: 7),
         "pass": Param("gold | platinum; default gold", _parse_pass, lambda _p: "gold")}),
    Scenario(
        "passport-tier",
        "the season running now one passholder XP short of a tier (tiers below it paid): the next won battle, auto "
        "win or claimed quest reaches it",
        "Campaign > a 3-star node > AUTO x1: the passholder tier popup over the auto-win rewards",
        _passport_tier,
        {"tier": Param("the tier to reach, 2..50; default the season's first tier without a free reward (else 2)",
                       _parse_int(2, 50), lambda _p: 0)}),
    Scenario(
        "club-war-registration",
        "the account (at the club conquest's level, in a club: its own when it has none) and its club in a new war's "
        "registration phase, nobody registered",
        "Home > Club Conquest: REGISTER (its popup asks first), MEMBERS (members needed)",
        _club_war_registration),
    Scenario(
        "player-level",
        "the account past the tutorial at a player level (raised only): the next load unlocks the features the level "
        "opens, and their guides start",
        "Home: the features of the level (e.g. 15: unit favourites, sorcerer stones; the towers' unlock and their guide)",
        _player_level,
        {"level": Param("player level, 1..90", _parse_int(1, 90))}),
    Scenario(
        "level-home-club",
        "level-home, and the account leading a club of its own (founded for it when it has none), as the club screens "
        "need",
        "Home, plain, in a club: the club tiles (club adventures, conquest) open the account's club",
        _level_home_club,
        {"level": Param("player level, 1..90", _parse_int(1, 90))}),
    Scenario(
        "level-home",
        "the account past the tutorial at a player level, as one that played up to it: the guides the level unlocks "
        "seen and today's login calendar day taken (marked claimed, its reward not granted)",
        "Home, plain: no guide, no daily login popup (the screen comparisons' common starting point)",
        _level_home,
        {"level": Param("player level, 1..90", _parse_int(1, 90))}),
    Scenario(
        "unit-view",
        "a unit at a level and gear tier, nothing equipped (granted when the account lacks it), for comparing the "
        "unit screens (details, gear, level up, ability) in one state; the account past the tutorial",
        "Home > Collection > the unit: its details; gear slot / LEVEL UP / an ability from there",
        _unit_view,
        {"unit": Param("unit name as its battle bundle names it (unit_<name>), e.g. ariel",
                       _parse_unit),
         "level": Param("unit level; default 1", _parse_int(1, 100), lambda _p: 1),
         "tier": Param("gear tier; default 1", _parse_int(1, 20), lambda _p: 1)}),
    Scenario(
        "tower-auto-complete",
        "a tower whose AUTO COMPLETE the app offers, in the state players reported it doing nothing: tower=event: "
        "tier I of the tower event running now cleared in this run (not restarted), with the energy for one auto "
        "complete; tower=endurance: VIP, Towers of Endurance tower I reached floor 3, restarted today and floor 1 won "
        "again; the account at the towers' level",
        "Home > Events > the tower event > tier I (event) or Home > Towers of Endurance > tower I (endurance): AUTO "
        "COMPLETE, OK: the rewards popup, the tier / tower on its furthest floor",
        _tower_auto_complete,
        {"tower": Param("event | endurance; default event", _parse_tower_kind, lambda _p: "event")}),
    Scenario(
        "tower-restart",
        "the tower event running now with tier I cleared in this run (its chest claimed) and tier II climbed to "
        "floor 3 (a hero defeated there, one damaged): the state right before restarting tier I; the account at "
        "the towers' level",
        "Home > Events > the tower event > tier I: RESTART, the warning's RESTART (every tier resets): the tiers 0 / "
        "N, tier II locked again; tier I on floor 1 with AUTO COMPLETE still lit, which opens tier II on floor 1",
        _tower_restart,
        {}),
    Scenario(
        "special-offer-sold-out",
        "a rotating special offer on sale now bought up to its limit (the account past the tutorial)",
        "Home > STORE > the special offers tab: the offer's card OUT OF STOCK, its buy button a countdown to the "
        "end of its run (no purchase)",
        _special_offer_sold_out,
        {"offer": Param("the offer's key (content/store/special_offers.json); default the first limited offer on "
                        "sale now", _parse_offer, lambda _p: "")}),
    Scenario(
        "arena-pack",
        "today's daily Arena Pack (or the Friendly Brawls reward) at `stars` of 10, none of its currency; the account "
        "at PvP's (Friendly Brawls') level",
        "BATTLE > PvP Modes (Friendly Brawls): the pack shows the stars; win battles to 10, tap it: claimed and opened "
        "(OPEN NOW when the currency is held)",
        _arena_pack,
        {"kind": Param("pvp (the Arena Pack) or social (the Friendly Brawls reward); default pvp", _parse_pack_kind,
                       lambda _p: "pvp"),
         "stars": Param("stars collected today, 0..10; default 7", _parse_int(0, 10), lambda _p: 7)}),
    Scenario(
        "inbox-claimed-mail",
        "reward mail already claimed (`claimed` gift mails), one gift still to claim, one with a zero attachment and "
        "one announcement in the inbox; the account past the tutorial",
        "Home > Inbox: with the setup screen's Inbox \"Rewards only\" only the gift still to claim is listed (and "
        "counted on the envelope); \"All mail\" lists them all",
        _inbox_claimed_mail,
        {"claimed": Param("claimed gift mails, 1..20; default 5", _parse_int(1, 20), lambda _p: 5)}),
)}


# --- spec, startup check, apply -------------------------------------------------------------------------------------

def parse(spec: str) -> tuple[Scenario, dict[str, Any]]:
    """`name[:k=v,...]` -> (scenario, parsed params with defaults). ScenarioError says what is wrong."""
    name, _, rest = spec.strip().partition(":")
    sc = SCENARIOS.get(name)
    if sc is None:
        raise ScenarioError(f"unknown scenario {name!r} (known: {', '.join(SCENARIOS)})")
    given: dict[str, str] = {}
    for part in filter(None, (x.strip() for x in rest.split(","))):
        k, eq, v = part.partition("=")
        k = k.strip()
        if not eq or k not in sc.params:
            raise ScenarioError(f"{name}: {part!r} is not one of {', '.join(f'{p}=...' for p in sc.params) or 'none'}")
        if k in given:
            raise ScenarioError(f"{name}: {k} given twice")
        given[k] = v.strip()
    out: dict[str, Any] = {}
    for k, prm in sc.params.items():  # in declaration order: a default may depend on an earlier param
        try:
            if k in given:
                out[k] = prm.parse(given[k])
            elif prm.default is not None:
                out[k] = prm.default(out)
            else:
                raise ValueError("is required")
        except ValueError as e:
            raise ScenarioError(f"{name}: {k} ({prm.doc}) {e}") from None
    if err := sc.check(out):
        raise ScenarioError(f"{name}: {err}")
    return sc, out


def apply(game: Game, public_id: str, spec: str) -> str:
    """Put the account into the scenario's state. ScenarioError when it cannot."""
    if game.settings.profile == "multiplayer":
        raise ScenarioError("the multiplayer profile never runs a scenario")
    if game.db.account_by_public_id(public_id) is None:
        raise ScenarioError(f"no account {public_id}")
    sc, params = parse(spec)
    from arcane_server import clock

    # in the player's own day, as the requests that read the state run (daily state: an expedition's spent units)
    with clock.player_timezone(game.timezone(public_id)):
        done = sc.apply(game, public_id, params)
    log.warning("scenario %s applied to %s: %s", spec, public_id, done)
    return done


def problems(s: Settings) -> list[str]:
    """Startup check (config.settings_problems)."""
    from arcane_server.config import LOOPBACK_HOSTS

    out = []
    if s.profile == "multiplayer":
        out += [f"{k}: quick-entry scenarios rewrite accounts and are for test servers only; the multiplayer profile "
                f"never runs one (unset {k})" for k, on in (("ARCANE_SCENARIO", s.scenario),
                                                            ("ARCANE_SCENARIO_ROUTE", s.scenario_route)) if on]
    if s.scenario_route and s.host not in LOOPBACK_HOSTS:
        out.append(f"ARCANE_SCENARIO_ROUTE needs a loopback ARCANE_HOST ({', '.join(LOOPBACK_HOSTS)}), not {s.host!r}: it "
                   "lets whoever reaches it rewrite any account")
    if s.scenario:
        try:
            parse(s.scenario)
        except ScenarioError as e:
            out.append(f"ARCANE_SCENARIO: {e}")
    return out


def on_login(game: Game, public_id: str) -> None:
    """Game.login: apply Settings.scenario to the account logging in, the first time after startup."""
    if not game.settings.scenario or game.scenario_applied:
        return
    game.scenario_applied = True
    try:
        apply(game, public_id, game.settings.scenario)
    except ScenarioError as e:
        log.error("scenario %s not applied to %s: %s", game.settings.scenario, public_id, e)


# --- HTTP (Settings.scenario_route) ---------------------------------------------------------------------------------

GAME: web.AppKey["Game"] = web.AppKey("scenarios_game")


def listing() -> list[dict[str, Any]]:
    return [{"name": s.name, "doc": s.doc, "lands": s.lands, "params": {k: p.doc for k, p in s.params.items()}}
            for s in SCENARIOS.values()]


async def http_list(request: web.Request) -> web.Response:
    return web.json_response(listing())


async def http_apply(request: web.Request) -> web.Response:
    game = request.app[GAME]
    try:
        body = await request.json()
        spec = str(body["scenario"])
        pid = str(body.get("player") or "")
        if not pid and body.get("anon_id"):
            acc = game.db.account_by_anon_id(str(body["anon_id"]))
            if acc is None:
                raise ScenarioError(f"no account logs in with anon_id {body['anon_id']!r} (log in once first)")
            pid = acc.public_id
        if not pid:
            raise ScenarioError('name the account: "player" (public id) or "anon_id"')
        done = apply(game, pid, spec)
    except (ValueError, KeyError, TypeError):
        return web.json_response({"error": 'body must be {"scenario": spec, "player" | "anon_id": ...}'}, status=400)
    except ScenarioError as e:
        return web.json_response({"error": str(e)}, status=400)
    return web.json_response({"applied": done, "lands": parse(spec)[0].lands, "player": pid})


def setup(app: web.Application, settings: Settings, game: Game) -> None:
    """Register the routes when Settings.scenario_route is on (problems: loopback only, never multiplayer)."""
    if not settings.scenario_route:
        return
    app[GAME] = game
    app.router.add_get("/scenarios", http_list)
    app.router.add_post("/scenarios/apply", http_apply)
