"""Club Expeditions (AExpeditionService + the club_expedition_battle_* battles of ABattleService).

The expedition is a club-wide dungeon of floors; each floor is a board of rooms (battle, deploy/"beacon",
treasure chest, boss, empty). Expedition content was server-only and is not in gamedata (only constants:
expeditionEnergy, expeditionStartEnergyCount, expeditionDamageBattleActivityTrackerId,
expeditionPointsPerDeployPower, the energy's energyConstants), so it is rebuilt here from what we have:

- Boards: tiers 4-9 have maps of their own, several per floor, one a season (content/expeditions/floor_maps.json:
  players' maps of the original; _map_board); tiers 1-3 use tier 4's. A battle room or beacon chamber may take only some
  categories (room_rule). An expedition started before the maps keeps the board it had (floor_layout.json, mirrored on
  odd floors). Floors and difficulties are 0-based (the client unlocks entrance i when i <= highest_unlocked_floor and
  sends the difficulty's list index).
- Visibility (measured on the device on every room of the layout): the entrance (0,0) is completed; a room next to a
  completed room is UNLOCKED, others LOCKED; empty and treasure rooms complete themselves as soon as they unlock. A
  treasure room then holds a chest for each member (`chest_rooms_with_pending_rewards`) until claim_chest_room.
- Battles: as measured on the device (game_mode 15, enemy AI, minions, battle_values,
  environment; -8 expedition energy per battle, +100 Club Expedition XP per win). A battle room has
  3, 5 or 10 battles; it completes when all are won. The boss room's health persists between attempts
  (damage = the expeditionDamageBattleActivityTrackerId activity value); defeating the boss completes the floor:
  a floor chest (PendingRaidReward) and the next floor unlocks.
- Deploy rooms: units deployed add their collection scores (what the client's chamber counts ahead of the answer)
  until the target is reached; deployed units are spent for the day (ExpeditionUnitStatus, refresh at the local
  midnight) and earn score * expeditionPointsPerDeployPower XP.
  Multiplayer (as in the live game): units used in battles are spent for the day too
  (Toggles.expedition_battle_unit_cooldown).
- Difficulties: the 9 tiers of the localization (CLUB_EXPEDITION_TIER_0n_*), enemy level/rarity/gear from the
  tiers' recommended values. Seasons last Toggles.expedition_season_s (live game: a week); a season is started by
  the club leader or a co-leader (as the client allows; the player always is a leader) choosing a difficulty.
- Milestones: Club Expedition XP (inventory item, reset each season) unlocks the season's personal milestone
  rewards; they are granted automatically and reported once in ExpeditionStatus.milestone_rewards (the client
  applies that delta).

Server-played members (Toggles.server_played_club_members, single-player): they progress the board too, pushing
toward the rooms the club has marked (mark_room), else along the cheapest way to the floor's boss, which they leave at
AI_BOSS_FLOOR for the player to finish; then the floor's beacons, then its other rooms, then the lower floors' rooms
left open. Their XP, battle wins and boss
damage are what they did (advance()).

Storage (main SQLite DB): expedition(club_id, season, data JSON) — club-wide board progress plus a "players"
section with each member's XP, chests, pending rewards, deployed units and battle in progress.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import re
import sqlite3
import uuid
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any, NamedTuple

from arcane_server import battle_bootstrap as bb
from arcane_server import battle_restrictions
from arcane_server import collection_power, content_data, clock, energy, remote_pve
from arcane_server.clock import day_end, day_start
from arcane_server.handlers import clubs, festivals
from arcane_server.handlers.campaign import MAX_SPELLS, MAX_SQUAD, Delta, grant_rewards
from arcane_server.inventory import consume_item, grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import RpcError, Session, rpc

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.gamedata import Gamedata


DAY = 86400
SEASON_S = 14 * DAY  # single-player default (config.Toggles.expedition_season_s; gamedata clubDungeonDurationS: 7 days)
DEFAULT_ORIGIN = 1549677600  # constants.clubDungeonStartTimestamp (expeditions replaced the club dungeon)
NUM_FLOORS = 5
OLD_ROOM_BATTLES = 3  # battles of a battle room of the old board, and at most of a small club's
SMALL_CLUB = 10  # members who play (server-played ones included); fewer get OLD_ROOM_BATTLES at most (ours)
ENERGY_COST = 8  # club_expedition_battle_start: inventory_delta expedition energy -8 (measured on the device)
BATTLE_XP = 100  # club_expedition_battle_end: +100 Club Expedition XP per won battle (measured on the device)
# Tier 9, measured on the device: a battle room lost / forfeited gives 25 points; the victory screen of a boss kill shows 125 XP
# in all = the damage-dealt BATTLE_XP + the kill's
LOSS_XP = 25
BOSS_KILL_XP = 25
DEPLOY_MAX_UNITS = 10  # characters a member may place in one chamber a day (EXPEDITION_DEPLOY_ROOM_NO_MORE_UNITS: "today")
DEPLOY_XP_KEPT = 0.93
DEPLOY_TARGET_UNITS = 6  # a small club's target = this many characters at the floor's enemy strength (ours)
# The other clubs' targets: the players' tier 7 notes have 93,500 for the categories a squad needs five of and 74,500 for
# Aladdin's four, so this much a character; the other tiers in proportion to their enemies' strength (estimate).
BEACON_SCORE, BEACON_SCORE_TIER, BEACON_STEP = 18_700, 7, 500
GAME_MODE_EXPEDITION = 15
GOLD, TRAINING, GEMS = 13, 26, 31
MILESTONE_ITEM = 6911782870902533  # MILESTONE_CLUB_EXPEDITION_REWARD_POINT
DEFAULT_ENERGY_ITEM = 6762349302677947
DEFAULT_DAMAGE_TRACKER = 310648117889606
LEADERBOARD_CACHE_S = 300

ENTRANCE = (0, 0)
EMPTY, BATTLE, DEPLOY, CHEST, BOSS = pb.EMPTY, pb.BATTLE, pb.DEPLOY, pb.CHEST, pb.BOSS

# (level, rarity, gear tier) recommended per difficulty, from CLUB_EXPEDITION_TIER_0n_RECOMMENDED
TIERS = ((20, 1, 2), (30, 2, 3), (35, 2, 3), (45, 3, 4), (60, 5, 5), (65, 5, 5), (70, 6, 6), (75, 6, 7), (80, 7, 7))
# Bosses with their own localization (EXPEDITION_BOSS_<key>_NAME / _DESC); unit ids from gamedata. One per floor, the
# same every season, as measured on the device in tier 9 in different weeks (2022-07..10: floor 1 Frollo, 2 Mulan, 3 Jafar,
# 4 Queen of Hearts, 5 Horned King; 2022-01 floor 4: Queen of Hearts again). The floor number is on screen for floors
# 1, 3 and 5; Mulan and the Queen of Hearts only by title. Frollo again 2023-12, Queen of Hearts 2023-06.
BOSSES = (("CLAUDEFROLLO", 2667239065995313), ("MULAN", 6569997645566663), ("JAFAR", 4505487594415447),
          ("QUEENOFHEARTS", 4655438307398817), ("HORNEDKING", 4996798494226789))
REF_BOSS = 4505487594415447  # the character whose collection score at the enemy stats sets the chamber targets (_ref_score)
# Boss battles carry the bosses' battle mutators (the battle script's mutator factory): Power of the Deep (aura
# EXPEDITION_BOSS_AURA: bosses act twice a turn, crowd-control immunities) and the boss's own (aura
# EXPEDITION_BOSS_<key>: Jafar's Hourglass, the Horned King's Cauldron Born, ...). Each shows its aura
# (`this.Pm(<aura id>)`); the ones that test a class test the playable heroes' (Md Queen of Hearts, $k Horned King), so
# the bosses are the playable units.
POWER_OF_THE_DEEP = 6401948849452079  # ie
BOSS_MUTATORS = {"JAFAR": 8110984863946374, "QUEENOFHEARTS": 4493620729725895, "HORNEDKING": 3806483472743622,
                 "MULAN": 7496227646976915, "CLAUDEFROLLO": 4168020298099573}  # l5, wf, D7, l1, C3
# Beacon chambers (deploy rooms): an active beacon chamber strengthens the floor's bosses until characters are assigned
# to it (CLUB_EXPEDITION_DEPLOY_ROOM_GIVES_BONUS, EXPEDITION_INFO). So every deploy room of the floor that is not
# completed adds one Light of the Beacon mutator to that floor's boss battle, club-wide, until it is completed; battle
# rooms get none (the battle room bootstrap of the server content has no mutators). The client counts the same rooms for
# four Beacon mutators (aura EXPEDITION_BEACON_<key>, boss only). Some of the floors' maps note which chamber lights
# which one: four chambers one of each, tier 6's two the first two. On the others the chambers take them in room order
# (estimate).
BEACONS = (("OFFENSE", 3863583983314361), ("DAMAGEREDUCTION", 3858666571712655), ("SPEED", 2415168790346849),
           ("TENACITY", 2737958661039794))
BEACON_CODES = {"of": "OFFENSE", "de": "DAMAGEREDUCTION", "sp": "SPEED", "te": "TENACITY"}  # in floor_maps.json

# Destined Explorers (the client's expedition info, EXPEDITION_INFO): per tier, the franchise whose characters are
# the floor's Destined Explorers, floor by floor (none on a floor the info does not list). Each names the gamedata
# unitRecommendation whose unit filter has exactly these categories: the boss room's recommended_units (the client's
# DESTINED EXPLORERS panel and squad suggestions) and, in the boss battle, the recommendation's grantMutator for those
# characters (the battle script's protection against the boss's ruinous powers).
_A, _I, _F, _T = ("ALADDIN",), ("THE_INCREDIBLES",), ("FROZEN",), ("TANGLED",)
DESTINED = (
    (_A, _A, _A, _A), (_A, _A, _A, _A), (_A, _A, _I, _I), (_A, _I, _A, _I, _F), (_A, _I, _A, _F, _T),
    (_A, _I, _F, _T, ("ADVENTURER",)), (_A, _I, _F, _T, ("JUNGLE_CRUISE",)),
    (_A, _I, _F, _T, ("ATLANTIS", "JUNGLE_CRUISE")), (_A, _I, _F, _T, ("ATLANTIS", "JUNGLE_CRUISE")),
)
EXP_BATTLE_LABEL = "EXP_BATTLE_TEMP"  # BATTLE ENEMIES, above each battle of a battle room (as in the game)

CHEST_MODEL = "store_expedition_chest_room_chest/expedition_chest_room_chest"
FLOOR_CHEST_MODEL = "store_expedition_floor_chest/expedition_floor_chest"
REWARD_ENVIRONMENT = "env_expedition_room_select/expedition_room_select"
BOSS_IMAGE = "icons_club_expeditions/club_expeditions_default"
DEPLOY_IMAGE = "icons_club_expeditions/club_expeditions_deploy_room"

# Reward items (gamedata; icons matched on the device): club coins (blue flag), Grand coins (gold / purple crown),
# Passholder coins (gold medallion), Gamma / Delta runes, Kida tokens (the expedition's exclusive character since
# 2022-03-08).
CLUB_COIN, GRAND_COIN, PASSHOLDER_COIN = 3058145459290044, 3368349137896609, 7707209185139104
GAMMA_RUNE, DELTA_RUNE, KIDA_TOKEN = 6221535176831871, 4010306196179359, 6857253224586277
# Boss / treasure chest items of the reward totals (CHEST_TOTALS), gamedata: Milo tokens (the unit promotion
# material, not the older UNIT_PROMO_MAT_MILO currency), Ultimate Chest tokens, the spell tokens of Trigger's Tower,
# Infinity Sided Die (SPELL_MAT_RANDOM) and Bucket O' Soldiers.
MILO_TOKEN, ULTIMATE_TOKEN = 1031323108933762, 6463010382463932
TRIGGER_TOKEN, DIE_TOKEN, BUCKET_TOKEN = 8577946658178907, 8301139718387521, 7765921330468482

# Club milestones: the club's XP is its members' sum; when it reaches a threshold every member can claim the reward, and
# both start over with each expedition. What each one gives on tiers 6-9 is a club's chart of the original's; tiers 1-5
# are not on it: tier 6's list, its gold, coins and runes scaled by tier / 6 (estimate). The chart's Kida tokens and the
# chests' (CHEST_TOTALS) make 16 on tier 9: a full clear a week reaches the original's cap of 114 in about seven.
CLUB_MILESTONES: dict[int, tuple[tuple[int, int], ...]] = {
    9: ((GOLD, 50_000), (GRAND_COIN, 5500), (CLUB_COIN, 9500), (PASSHOLDER_COIN, 1000), (GOLD, 800_000),
        (ULTIMATE_TOKEN, 100), (PASSHOLDER_COIN, 1000), (CLUB_COIN, 10_000), (PASSHOLDER_COIN, 2000), (GAMMA_RUNE, 10),
        (DELTA_RUNE, 10), (KIDA_TOKEN, 5), (GAMMA_RUNE, 20), (DELTA_RUNE, 15), (KIDA_TOKEN, 5)),
    8: ((GOLD, 35_000), (GRAND_COIN, 5500), (CLUB_COIN, 5000), (PASSHOLDER_COIN, 1000), (GOLD, 275_000),
        (ULTIMATE_TOKEN, 100), (PASSHOLDER_COIN, 1000), (CLUB_COIN, 10_000), (PASSHOLDER_COIN, 2000), (GAMMA_RUNE, 10),
        (DELTA_RUNE, 5), (KIDA_TOKEN, 2), (GAMMA_RUNE, 10), (DELTA_RUNE, 5), (KIDA_TOKEN, 3)),
    7: ((GOLD, 15_000), (GRAND_COIN, 5500), (CLUB_COIN, 5000), (PASSHOLDER_COIN, 1000), (GOLD, 150_000),
        (ULTIMATE_TOKEN, 100), (PASSHOLDER_COIN, 1000), (CLUB_COIN, 6000), (PASSHOLDER_COIN, 2000), (KIDA_TOKEN, 1),
        (GAMMA_RUNE, 15), (KIDA_TOKEN, 2)),
    6: ((GOLD, 10_000), (GRAND_COIN, 5500), (CLUB_COIN, 4500), (PASSHOLDER_COIN, 500), (GOLD, 135_000),
        (ULTIMATE_TOKEN, 100), (PASSHOLDER_COIN, 1000), (CLUB_COIN, 5000), (PASSHOLDER_COIN, 1000),
        (PASSHOLDER_COIN, 1000), (GAMMA_RUNE, 10), (KIDA_TOKEN, 1)),
}
CHART_TIER = min(CLUB_MILESTONES)  # the lowest tier on the chart
SCALED_BELOW_CHART = frozenset({GOLD, CLUB_COIN, PASSHOLDER_COIN, GAMMA_RUNE})
MILESTONE_ART = {GOLD: "store_coins_2x_m/coins_2x_m", GRAND_COIN: "store_2x_currency_grand/2x_currency_grand",
                 CLUB_COIN: "store_coins_2x_club/coins_2x_club",
                 PASSHOLDER_COIN: "store_coins_2x_passholder/coins_2x_passholder",
                 ULTIMATE_TOKEN: "store_chest_2x_ultimate_1x/chest_2x_ultimate_1x",
                 GAMMA_RUNE: "store_pouch_2x_ability_gamma/pouch_2x_ability_gamma",
                 DELTA_RUNE: "store_pouch_2x_ability_delta/pouch_2x_ability_delta",
                 KIDA_TOKEN: "store_char_2x_kida/char_2x_kida"}
# Thresholds: the first three are known (measured on the device, tier 9) and hold on every tier, as a battle earns the same XP on every
# tier. The later ones are not known: even steps from there to CLUB_MILESTONE_LAST of the tier's loss-free full clear
# (full_clear_xp), rounded down to CLUB_MILESTONE_STEP (estimate), so a club that clears the board earns them all, as
# the original meant (in 2022-02 the thresholds of tiers 6-8 were lowered for it).
CLUB_MILESTONES_KNOWN = (5000, 10_000, 15_000)
CLUB_MILESTONE_LAST = 0.95
CLUB_MILESTONE_STEP = 500
CLUB_MILESTONE_PACE = 5000  # the known ones are this far apart; the later ones never further (estimate)
# Server-played members (Toggles.server_played_club_members) play the board themselves (estimates): each looks in
# every AI_VISIT_S (seeded per member and season, the first visit AI_FIRST_VISIT_S after the start) and spends the
# expedition energy the gamedata gives them (start count, regeneration, cap) at ENERGY_COST a battle, after filling the
# beacon chamber on their way with characters they have not used that day.
AI_VISIT_S = (8 * 3600, 30 * 3600)
AI_FIRST_VISIT_S = (600, 12 * 3600)
AI_SQUAD = 5  # characters an AI member brings: its strongest not used today
AI_WIN_SLOPE = 6.0  # battle room win chance = logistic(AI_WIN_SLOPE * (squad / enemies - 1)): even strength wins half
AI_BOSS_SHARE = 0.35  # boss health an even-strength squad removes per battle (x0.7-1.3; strong tier 9 squads measured
# on the device kill a full boss in one battle)
AI_BOSS_FLOOR = 0.10  # the members stop at 10% of a boss's health: the player deals the final blow and gets the floor
# chest (raids stop at 1% of a far larger pool, raids.AI_HEALTH_FLOOR)
AI_MAX_ACTIONS = 30  # actions in one visit at most (beacon deployments + battles)


def _now() -> int:
    return clock.now()


def _rng(*parts: object) -> random.Random:
    return random.Random(hashlib.sha256("|".join(map(str, parts)).encode()).digest())


def _id(*parts: object) -> int:
    """A stable 52-bit id (the size of gamedata ids)."""
    return _rng("id", *parts).getrandbits(52) | (1 << 48)


# =====================================================================================
# Static content
# =====================================================================================


def _const(game: Game, key: str, default: Any) -> Any:
    return game.gamedata.single("constants").get(key, default) or default


def energy_item(game: Game) -> int:
    return int(_const(game, "expeditionEnergy", DEFAULT_ENERGY_ITEM))


# What a room of a floor map asks for, by the map's code: its characters' categories (any of them).
NEEDS: dict[str, tuple[str, ...]] = {
    "ANY": (), "ADV": ("ADVENTURER",), "ALA": ("ALADDIN",), "DTH": ("DOWNTOWN_HERO",), "DTV": ("DOWNTOWN_VILLAIN",),
    "FRO": ("FROZEN",), "GAR": ("GARGOYLES",), "INC": ("THE_INCREDIBLES",), "KIN": ("KINGDOM",), "OCE": ("OCEANIC",),
    "ONG": ("ONWARD", "GARGOYLES"), "ONW": ("ONWARD",), "PET": ("PETER_PAN",), "TAN": ("TANGLED",), "WIL": ("WILDS",),
}
WIDER_NEED = {"GAR": "ONG", "ONW": "ONG"}  # asked for instead where the category has no rule of its own
ROOM_RULE = re.compile(r"CLUB_EXPEDITION_ROOM_REQUIREMENT_DESC_(\w+?)(?:_TIER_(\d))?")
# How many characters of its category a battle room asks for, where the gamedata has several rules for a tier: up to tier
# 6 what the players' maps note (3, these 5), above it the most (their tier 7 notes: 5 of the Kingdom, 4 of Aladdin).
ASKED, ASKED_MORE, MOST_FROM_TIER = 3, frozenset({"ADVENTURER", "OCEANIC"}), 7
FIRST_MAPPED_TIER = 4  # the lowest tier the players mapped; the tiers below use its maps (estimate)
ROCKS = ("node_rock_A", "node_rock_B", "node_rock_C", "node_rock_D", "node_rock_F")


@dataclass(frozen=True)
class Room:
    index: int
    x: int
    y: int
    type: int
    battles: int = 0  # a battle room's battles
    need: str = "ANY"  # NEEDS key: whom a battle room or beacon chamber takes
    beacon: str = ""  # BEACONS key of a beacon chamber, "" where the map does not note it


@dataclass(frozen=True)
class Floor:
    rooms: tuple[Room, ...]
    props: tuple[pb.ExpeditionProp, ...]

    def at(self, x: int, y: int) -> Room | None:
        return next((r for r in self.rooms if (r.x, r.y) == (x, y)), None)


class Plan(NamedTuple):
    """Which boards an expedition is played on: fixed when the club starts it."""

    season: int  # picks each floor's map
    small: bool  # a club of fewer than SMALL_CLUB
    difficulty: int  # the tier, 0-based


def plan_of(st: dict[str, Any]) -> Plan | None:
    """The state's Plan; None = the old board, for an expedition started before the floors had maps."""
    return Plan(int(st["season"]), bool(st.get("small")), int(st["difficulty"])) if st.get("maps") else None


def floor_board(st: dict[str, Any], floor: int) -> Floor:
    return plan_board(plan_of(st), floor)


def plan_board(plan: Plan | None, floor: int) -> Floor:
    if plan is None:
        return _old_board(floor)
    maps = floor_maps(plan.difficulty)[floor]
    return _map_board(max(plan.difficulty, FIRST_MAPPED_TIER - 1), floor, plan.season % len(maps), plan.small)


def floor_maps(difficulty: int) -> list[list[list[str]]]:
    """A tier's maps, per floor."""
    return content_data.doc("expeditions/floor_maps.json")["tiers"][str(max(difficulty + 1, FIRST_MAPPED_TIER))]


@cache
def _map_board(difficulty: int, floor: int, version: int, small: bool) -> Floor:
    """A floor map (content expeditions/floor_maps.json, one string per row, one word per cell): START, "_" an empty
    room, <need><battles> a battle room, *<need> a beacon chamber (with -<BEACON_CODES> where its
    Beacon is noted), CHEST, BOSS, "o" a rock, "." nothing. The entrance is
    (0, 0), rows run from the far side (highest y) to the near one; rooms are indexed in (x, y) order."""
    grid = [row.split() for row in floor_maps(difficulty)[floor][version]]
    [(sx, sy)] = [(x, y) for y, row in enumerate(grid) for x, cell in enumerate(row) if cell == "START"]
    kinds = {"START": EMPTY, "_": EMPTY, "CHEST": CHEST, "BOSS": BOSS}
    cells, props = [], []
    for y, row in enumerate(grid):
        for x, cell in enumerate(row):
            at = (x - sx, sy - y)
            if cell == ".":
                continue
            if cell == "o":
                rock = _rng("rock", difficulty, floor, version, *at).choice(ROCKS)
                props.append(pb.ExpeditionProp(x=at[0], y=at[1], prefab=f"expeditions_board/{rock}", size_x=1, size_y=1))
            elif cell in kinds:
                cells.append((*at, kinds[cell], 0, "ANY"))
            elif cell[0] == "*":
                need, _, beacon = cell[1:].partition("-")
                cells.append((*at, DEPLOY, 0, need, BEACON_CODES[beacon] if beacon else ""))
            else:
                n = int(cell[3:])
                cells.append((*at, BATTLE, min(n, OLD_ROOM_BATTLES) if small else n, cell[:3]))
    return Floor(tuple(Room(i, *c) for i, c in enumerate(sorted(cells))), tuple(props))


@cache
def _template() -> pb.ExpeditionFloorLayout:
    return content_data.message("expeditions/floor_layout.json", "layout", pb.ExpeditionFloorLayout)


@cache
def _old_board(floor: int) -> Floor:
    """The board every floor had before the maps: one layout, mirrored left/right on odd floors."""
    t = _template()
    mirror = floor % 2 == 1
    cells = sorted(((-r.x if mirror else r.x), r.y, r.type) for r in t.rooms)
    rooms = tuple(Room(i, x, y, typ, OLD_ROOM_BATTLES if typ == BATTLE else 0) for i, (x, y, typ) in enumerate(cells))
    props = []
    for p in t.props:
        q = pb.ExpeditionProp()
        q.CopyFrom(p)
        if mirror:
            q.x = -(p.x + max(p.size_x, 1) - 1)
        props.append(q)
    return Floor(rooms, tuple(props))


@cache
def _room_rules(gd: Gamedata) -> tuple[dict[tuple[int, frozenset[str]], int], dict[frozenset[str], int]]:
    """The gamedata battle restrictions of expedition rooms: ({(tier 1..9, categories): battle room rule}, {categories:
    beacon chamber rule}). A battle rule asks for a number of characters of the categories (none: stars and gear only);
    of several, by ASKED. A beacon rule only names the categories a character must be in."""
    names = {int(c["id"]): c["nameKey"].removeprefix("UNIT_CATEGORY_") for c in gd.table("unitCategory")}
    battle: dict[tuple[int, frozenset[str]], tuple[int, int]] = {}
    beacon: dict[frozenset[str], int] = {}
    for r in gd.table("battleRestriction"):
        m = ROOM_RULE.fullmatch(r.get("descriptionKey") or "")
        if m is None:
            continue
        filters = battle_restrictions.required_filters(r)
        if m[2] is None:
            cats = frozenset(names[int(c)] for c in (r.get("unitFilter") or {}).get("categories") or ())
            beacon[cats] = min(int(r["id"]), beacon.get(cats, int(r["id"])))
            continue
        cats = frozenset(names[int(c)] for _, f in filters for c in f["categories"])
        if not cats and m[1] != "DEFAULT":
            continue  # a row that names a category only in its text
        tier, n = int(m[2]), sum(n for n, _ in filters)
        fit = -n if tier >= MOST_FROM_TIER else abs(n - (5 if cats <= ASKED_MORE else ASKED))
        battle[tier, cats] = min((fit, int(r["id"])), battle.get((tier, cats), (fit, int(r["id"]))))
    return {k: rule for k, (_, rule) in battle.items()}, beacon


def battle_rule(gd: Gamedata, difficulty: int, need: str) -> int:
    """The battle restriction of a battle room that asks for `need` (NEEDS), 0 on a tier without such a rule."""
    rules, _ = _room_rules(gd)
    rule = rules.get((difficulty + 1, frozenset(NEEDS[need])), 0)
    return battle_rule(gd, difficulty, WIDER_NEED[need]) if not rule and need in WIDER_NEED else rule


def beacon_rule(gd: Gamedata, need: str) -> int:
    """The battle restriction whose categories a beacon chamber's characters must be in, 0 for a chamber that takes
    everybody."""
    return _room_rules(gd)[1].get(frozenset(NEEDS[need]), 0) if NEEDS[need] else 0


def room_rule(gd: Gamedata, difficulty: int, r: Room) -> int:
    """The battle restriction of a battle room or beacon chamber (0: everybody may come)."""
    if r.type == DEPLOY:
        return beacon_rule(gd, r.need)
    return battle_rule(gd, difficulty, r.need) if r.type == BATTLE else 0


def room_title(rule: int, r: Room) -> str:
    """The battle room popup's banner: the category it asks for, else NO RESTRICTIONS."""
    return f"UNIT_CATEGORY_{NEEDS[r.need][0]}" if rule and NEEDS[r.need] else "EXPEDITION_NO_REQUIREMENT_ROOMS"


def plan_problems(game: Game) -> list[str]:
    """Startup check: every tier has maps for every floor, each with one boss room and a treasure chamber exactly where
    the tier's chests have one, and somebody can meet every rule their rooms use."""
    gd, problems = game.gamedata, []
    for d in range(len(TIERS)):
        maps = floor_maps(d)
        if len(maps) != NUM_FLOORS or not all(maps):
            problems.append(f"floor_maps.json: tier {d + 1} does not have maps for {NUM_FLOORS} floors")
            continue
        rules = set()
        for f, versions in enumerate(maps):
            for v in range(len(versions)):
                rooms = _map_board(max(d, FIRST_MAPPED_TIER - 1), f, v, False).rooms
                rules |= {room_rule(gd, d, r) for r in rooms if r.type == BATTLE}
                for name, kind, want in (("boss room", BOSS, 1), ("treasure chamber", CHEST, int(bool(_chest_table(d)[1][f])))):
                    if (n := sum(r.type == kind for r in rooms)) != want:
                        problems.append(f"tier {d + 1} floor {f + 1} map {v + 1}: {n} {name}s, not {want}")
        problems += [f"tier {d + 1}: battle room rule {rule}: {why}" for rule in sorted(rules)
                     if (why := battle_restrictions.unsatisfiable(gd, rule))]
    return problems


@cache
def _battle_template() -> tuple[pb.BattleLib_Bootstrap, int]:
    """The expedition battle of the server content (bootstrap) and its enemy AI."""
    bs = bb.original_bootstrap("expedition/battle")
    ai = next((p.ai_content_id for p in bs.players if not p.is_human), 0)
    return bs, ai


@cache
def _minions() -> tuple[pb.BattleLib_Bootstrap.Unit, ...]:
    """The expedition enemies of the server content (one per definition id)."""
    seen: dict[int, pb.BattleLib_Bootstrap.Unit] = {}
    for p in _battle_template()[0].players:
        if not p.is_human:
            for sq in p.squads:
                for u in sq.units:
                    seen.setdefault(u.definition_id, u)
    return tuple(seen[k] for k in sorted(seen))


def tier(difficulty: int) -> tuple[int, int, int]:
    return TIERS[min(max(difficulty, 0), len(TIERS) - 1)]


def enemy_stats(difficulty: int, floor: int) -> tuple[int, int, int]:
    """The enemies' (level, rarity, gear tier), the same on every floor: one tier below the recommended values. Tier 9
    (recommended L80, 7 stars, G7+) fought L75 / 6 stars / G7 bosses and battle-room enemies on floors 1, 2, 3 and 5
    (measured on the device: turn-order cards; every boss bar 3 segments = 14.4k health at these stats); the other
    tiers follow the same step (estimate). `floor` kept for callers."""
    return tier(difficulty - 1) if difficulty > 0 else tier(0)


def battle_waves(gd: Gamedata, season: int, difficulty: int, floor: int, index: int, battle: int) -> list[list[int]]:
    """A battle room battle's enemies by wave: 3 minions, then 2-3 playable characters (measured on the device:
    every battle lists at least 5 enemies, playable characters and minions, fought in 2 waves with 3 in
    the first; characters fight in the last wave as everywhere in the game). Which ones is ours (seeded)."""
    from arcane_server.game import playable_units

    rng = _rng("enemies", season, difficulty, floor, index, battle)
    minions = [u.definition_id for u in _minions()]
    heroes = sorted(int(u["id"]) for u in playable_units(gd))
    return [[rng.choice(minions) for _ in range(3)], rng.sample(heroes, rng.randint(2, 3))]


def battle_enemies(gd: Gamedata, season: int, difficulty: int, floor: int, index: int, battle: int) -> list[int]:
    return [i for w in battle_waves(gd, season, difficulty, floor, index, battle) for i in w]


def boss_minions(season: int, difficulty: int, floor: int, index: int) -> list[int]:
    """The minions at the floor boss's side (the expedition enemies of the server content)."""
    ids = [u.definition_id for u in _minions()]
    rng = _rng("enemies", season, difficulty, floor, index, 0)
    return [rng.choice(ids) for _ in range(3)]


def boss_of(season: int, floor: int) -> tuple[str, int]:
    """The boss of `floor` (0-based); `season` kept for callers, the bosses do not rotate."""
    return BOSSES[floor % len(BOSSES)]


def _ref_unit(difficulty: int, floor: int) -> pb.Unit:
    level, rarity, gear = enemy_stats(difficulty, floor)
    return pb.Unit(definition_id=REF_BOSS, level=level, rarity=rarity, gear_tier=gear, gear_slot_equipped=[True] * 6)


def _ref_score(game: Game, difficulty: int, floor: int) -> int:
    """The collection score of a character at the floor's enemy level, stars and gear tier (gear fully equipped,
    abilities not counted): the strength a chamber's target is measured in (estimate)."""
    return collection_power.scores_for(game.gamedata).unit(_ref_unit(difficulty, floor))


def deploy_target(game: Game, st: dict[str, Any], floor: int, r: Room) -> int:
    return _deploy_target(game.gamedata, int(st["difficulty"]), floor, plan_of(st), r)


def _deploy_target(gd: Gamedata, difficulty: int, floor: int, plan: Plan | None, r: Room) -> int:
    """The collection score that puts out beacon chamber `r`: BEACON_SCORE for every character a squad of its category
    needs, in the tier's proportion; DEPLOY_TARGET_UNITS characters for a small club (and on the old board)."""
    score = collection_power.scores_for(gd).unit
    if plan is None or plan.small:
        return max(1, score(_ref_unit(difficulty, floor)) * DEPLOY_TARGET_UNITS)
    rule = gd.by_id("battleRestriction").get(battle_rule(gd, difficulty, r.need))
    asked = sum(n for n, _ in battle_restrictions.required_filters(rule)) if rule else 0
    target = BEACON_SCORE * (asked or AI_SQUAD) * score(_ref_unit(difficulty, floor)) / score(_ref_unit(BEACON_SCORE_TIER - 1, floor))
    return int(target) // BEACON_STEP * BEACON_STEP


def deploy_score(game: Game, units: list[pb.Unit]) -> int:
    """What characters add to a beacon chamber: their collection scores, as the client's chamber counts the picks
    ahead of the answer (its progress bar's gain)."""
    scores = collection_power.scores_for(game.gamedata)
    return sum(scores.unit(u) for u in units)


def boss_unit(game: Game, season: int, difficulty: int, floor: int) -> pb.BattleLib_Bootstrap.Unit:
    level, rarity, gear = enemy_stats(difficulty, floor)
    return bb.gamedata_unit(game.gamedata, boss_of(season, floor)[1], level, rarity, gear, enemy=True)


def _round(n: float) -> int:
    step = 1000 if n >= 10_000 else 100 if n >= 1_000 else 5 if n >= 50 else 1
    return max(1, int(round(n / step)) * step)


# Boss and treasure chests: what one full expedition gives (all 5 floor boss chests + every treasure-chamber chest; the
# milestones not included), per tier (tiers 4-9, boss and treasure chests only; estimates). The table may not list
# everything: the items it lists (LISTED_ITEMS) have its totals exactly, the others come from elsewhere (NOT_LISTED).
# Tiers 1-3 are not in it: ours (estimate), tier 4's amounts times tier / 4, Grand / Ultimate Chest coins the same on
# every tier as in the table.
# (item, total) per tier 1..9.
EXPECTED_TOTALS: tuple[dict[int, int], ...] = (
    {GOLD: 7_500, CLUB_COIN: 1_325, TRIGGER_TOKEN: 1, DIE_TOKEN: 1, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},  # estimate
    {GOLD: 15_000, CLUB_COIN: 2_650, TRIGGER_TOKEN: 3, DIE_TOKEN: 1, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},  # estimate
    {GOLD: 22_500, CLUB_COIN: 3_950, TRIGGER_TOKEN: 4, DIE_TOKEN: 2, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},  # estimate
    {GOLD: 30_000, CLUB_COIN: 5_275, TRIGGER_TOKEN: 5, DIE_TOKEN: 2, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
    {GOLD: 53_500, CLUB_COIN: 11_400, TRIGGER_TOKEN: 10, DIE_TOKEN: 10, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
    {GOLD: 127_000, CLUB_COIN: 7_675, DIE_TOKEN: 10, BUCKET_TOKEN: 10, MILO_TOKEN: 11, GAMMA_RUNE: 6,
     GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
    {GOLD: 135_000, CLUB_COIN: 9_500, DIE_TOKEN: 15, BUCKET_TOKEN: 15, MILO_TOKEN: 10, KIDA_TOKEN: 2, GAMMA_RUNE: 12,
     GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
    {GOLD: 250_000, CLUB_COIN: 11_250, DIE_TOKEN: 10, BUCKET_TOKEN: 10, MILO_TOKEN: 11, KIDA_TOKEN: 3, GAMMA_RUNE: 15,
     DELTA_RUNE: 6, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
    {GOLD: 375_500, CLUB_COIN: 15_625, DIE_TOKEN: 10, BUCKET_TOKEN: 10, MILO_TOKEN: 13, KIDA_TOKEN: 6, GAMMA_RUNE: 20,
     DELTA_RUNE: 10, GRAND_COIN: 5_500, ULTIMATE_TOKEN: 100},
)
LISTED_ITEMS = frozenset({GOLD, CLUB_COIN, TRIGGER_TOKEN, DIE_TOKEN, BUCKET_TOKEN, MILO_TOKEN, KIDA_TOKEN, GAMMA_RUNE,
                         DELTA_RUNE, GRAND_COIN, ULTIMATE_TOKEN})
# Not in the table, per tier 1..9: Passholder coins (tier 9's floor 5 boss chest: 1,000, measured on the device; players'
# notes of tier 7's chests: 3,500 in all; the tiers below by tier / 7, those above the same, estimate).
NOT_LISTED: dict[int, tuple[int, ...]] = {PASSHOLDER_COIN: (500, 1_000, 1_500, 2_000, 2_500, 3_000, 3_500, 3_500, 3_500)}
CHEST_TOTALS: tuple[dict[int, int], ...] = tuple(
    {**listed, **{item: per_tier[t] for item, per_tier in NOT_LISTED.items()}} for t, listed in enumerate(EXPECTED_TOTALS))
# How a tier's total is split over the chests: (boss chest of floors 1-5, treasure chamber of floors 1-5), in these
# proportions (CHEST_STEP granularity). Tiers 1-7: tier 7's chests as players noted them; what their notes leave out
# (floor 3's treasure chamber, part of floor 5's) is what the totals leave. Tiers 8-9: tier 9's boss chests of floors 1
# and 5 as measured, the rest as on tier 7 (estimate).
_LAST = ((0, 0, 0, 0, 0), (0, 0, 0, 0, 1))  # all of it in the last treasure chamber
_LOW: dict[int, tuple[tuple[int, ...], tuple[int, ...]]] = {
    GOLD: ((12_500, 15_000, 17_500, 20_000, 25_000), (0, 0, 15_000, 15_000, 15_000)),
    CLUB_COIN: ((950, 1_050, 1_750, 1_250, 1_500), (0, 0, 1_000, 1_000, 1_000)),
    MILO_TOKEN: ((0, 0, 0, 0, 0), (0, 0, 3, 3, 4)),
    KIDA_TOKEN: ((0, 0, 0, 1, 1), (0, 0, 0, 0, 0)),
    PASSHOLDER_COIN: ((0, 0, 0, 1_000, 1_000), (0, 0, 0, 500, 1_000)),
    GAMMA_RUNE: ((0, 0, 0, 3, 5), (0, 0, 0, 0, 4)),
    TRIGGER_TOKEN: ((0, 0, 0, 0, 0), (0, 0, 1, 1, 1)),
    DIE_TOKEN: ((0, 0, 0, 0, 0), (0, 0, 5, 5, 5)),
    BUCKET_TOKEN: ((0, 0, 0, 0, 0), (0, 0, 5, 5, 5)),
    GRAND_COIN: _LAST, ULTIMATE_TOKEN: _LAST,
}
_HIGH: dict[int, tuple[tuple[int, ...], tuple[int, ...]]] = {
    GOLD: ((25_000, 38_500, 52_500, 66_500, 80_000), (0, 28_000, 28_000, 28_500, 28_500)),
    CLUB_COIN: ((2_000, 2_125, 2_250, 2_375, 2_500), (0, 1_075, 1_100, 1_100, 1_100)),
    MILO_TOKEN: ((0, 0, 0, 0, 0), (0, 3, 3, 3, 4)),
    KIDA_TOKEN: ((1, 1, 1, 1, 2), (0, 0, 0, 0, 0)),
    PASSHOLDER_COIN: _LOW[PASSHOLDER_COIN],
    GAMMA_RUNE: ((0, 0, 0, 0, 10), (0, 2, 2, 3, 3)),
    DELTA_RUNE: ((0, 0, 0, 0, 5), (0, 1, 1, 1, 2)),
    DIE_TOKEN: ((0, 0, 0, 0, 0), (0, 2, 2, 3, 3)),
    BUCKET_TOKEN: ((0, 0, 0, 0, 0), (0, 2, 2, 3, 3)),
    GRAND_COIN: _LAST, ULTIMATE_TOKEN: _LAST,
}
CHEST_SPLIT = (_LOW,) * 7 + (_HIGH,) * 2  # per tier 1..9
CHEST_STEP = {GOLD: 500, CLUB_COIN: 25}  # the table's amounts are multiples of these; other items count by one


@cache
def _chest_table(difficulty: int) -> tuple[tuple[tuple[tuple[int, int], ...], ...], ...]:
    """(boss chest per floor, treasure-chamber chest per floor) of a tier: each item's total split in CHEST_SPLIT's
    proportions by largest remainder (ties to the deeper chest), so the chests add up to CHEST_TOTALS exactly. A floor
    without a treasure chamber has an empty one."""
    difficulty = min(max(difficulty, 0), len(CHEST_TOTALS) - 1)
    chests: list[list[tuple[int, int]]] = [[] for _ in range(2 * NUM_FLOORS)]
    for item, total in CHEST_TOTALS[difficulty].items():
        step = CHEST_STEP.get(item, 1)
        weights = [w for part in CHEST_SPLIT[difficulty][item] for w in part]
        shares = [w * (total // step) / sum(weights) for w in weights]
        units = [int(x) for x in shares]
        for i in sorted(range(len(shares)), key=lambda i: (units[i] - shares[i], -i))[:total // step - sum(units)]:
            units[i] += 1
        for chest, n in zip(chests, units, strict=True):
            if n:
                chest.append((item, n * step))
    return tuple(map(tuple, chests[:NUM_FLOORS])), tuple(map(tuple, chests[NUM_FLOORS:]))


def content_problems(game: Game) -> list[str]:
    """Startup check: the chest tables cover every tier, resolve in gamedata and split exactly; every tier's club
    milestones rise and a loss-free full clear reaches them all (milestone_problems)."""
    return plan_problems(game) + chest_problems(game) + milestone_problems(game)


def milestone_problems(game: Game) -> list[str]:
    """Every tier's club milestone thresholds rise strictly, and the last is within the tier's loss-free full clear
    (full_clear_xp), on every plan: a club that clears the board earns every milestone."""
    problems = []
    for d in range(len(TIERS)):
        seasons = range(max(map(len, floor_maps(d))))
        for plan in (None, *(Plan(season, small, d) for season in seasons for small in (False, True))):
            needs, full = _milestone_needs(game.gamedata, d, plan), _full_clear_xp(game.gamedata, d, plan)
            if any(a >= b for a, b in zip(needs, needs[1:])):
                problems.append(f"tier {d + 1}, {plan}: club milestone thresholds {needs} do not rise")
            if needs[-1] > full:
                problems.append(f"tier {d + 1}, {plan}: the last club milestone needs {needs[-1]} XP, a full clear earns {full}")
    return problems


def chest_problems(game: Game) -> list[str]:
    """The chest tables cover every tier, resolve in gamedata and split exactly."""
    items_ = game.gamedata.by_id("inventoryItem")
    problems = [] if len(CHEST_TOTALS) == len(TIERS) else [f"CHEST_TOTALS has {len(CHEST_TOTALS)} tiers, not {len(TIERS)}"]
    problems += [f"NOT_LISTED item {i} is also in LISTED_ITEMS" for i in NOT_LISTED if i in LISTED_ITEMS]
    problems += [f"NOT_LISTED item {i} does not cover every tier" for i, v in NOT_LISTED.items() if len(v) != len(TIERS)]
    problems += [f"tier {t}: item {i} is not in LISTED_ITEMS" for t, totals in enumerate(EXPECTED_TOTALS, 1)
                 for i in totals if i not in LISTED_ITEMS]
    for t, totals in enumerate(CHEST_TOTALS, 1):
        for item, total in totals.items():
            if item not in items_:
                problems.append(f"tier {t}: unknown chest item {item}")
            if not any(w for part in CHEST_SPLIT[t - 1].get(item, ()) for w in part):
                problems.append(f"tier {t}: no CHEST_SPLIT for item {item}")
            elif total % CHEST_STEP.get(item, 1):
                problems.append(f"tier {t}: item {item} total {total} is not a multiple of {CHEST_STEP.get(item, 1)}")
    return problems


def chest_rewards(difficulty: int, floor: int) -> list[tuple[int, int]]:
    """A treasure chamber's chest (see CHEST_TOTALS / CHEST_SPLIT)."""
    chests = _chest_table(difficulty)[1]
    return list(chests[floor] or next(filter(None, chests)))  # the old board had one on every floor


def floor_rewards(difficulty: int, floor: int) -> list[tuple[int, int]]:
    """The floor (boss) chest (see CHEST_TOTALS / CHEST_SPLIT)."""
    return list(_chest_table(difficulty)[0][floor])


# =====================================================================================
# Seasons and state
# =====================================================================================


def season_length(game: Game) -> int:
    return int(game.settings.toggles.expedition_season_s) or SEASON_S


def season_of(game: Game, now: int) -> tuple[int, int, int]:
    """(season index, start, end) of the season containing `now`. Seasons count from
    constants.clubDungeonStartTimestamp (a Saturday 02:00 UTC; the weekly expedition that ended on
    2022-02-12 falls on it). Game time (clock.py)."""
    origin = int(_const(game, "clubDungeonStartTimestamp", DEFAULT_ORIGIN))
    length = season_length(game)
    k = max(0, (now - origin) // length)
    return k, origin + k * length, origin + (k + 1) * length


def floor_unlock_times(game: Game, st: dict[str, Any], now: int) -> list[int]:
    """When each floor's unlock timer expires (since 2021-12-18: each floor has a 24-hour timer that starts
    when the previous floor unlocks; floor 2's starts when the club starts the expedition). Before the start the
    timers count from now. Delay 0 (single-player): every floor's timer has expired at the start. Game time."""
    delay = int(game.settings.toggles.expedition_floor_unlock_s)
    base = int(st.get("started_at") or season_of(game, now)[1]) if st["started"] else now
    return [base + f * delay for f in range(NUM_FLOORS)]


def unlocked_floor(game: Game, st: dict[str, Any], now: int) -> int:
    """Highest floor the club can enter: its boss progress (st["highest"]), capped by the floor unlock timers
    (a floor stays closed until its timer expires, even when the boss before it is defeated)."""
    timers = floor_unlock_times(game, st, now)
    return min(int(st["highest"]), max(f for f in range(NUM_FLOORS) if timers[f] <= now))


def season_id(season: int) -> int:
    return _id("season", season)


def floor_id(season: int, difficulty: int, floor: int) -> int:
    return _id("floor", season, difficulty, floor)


def milestone_table_id(season: int) -> int:
    return _id("milestones", season)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS expedition (club_id TEXT NOT NULL, season INTEGER NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(club_id, season));
"""
# Connections whose schema exists; the connection is kept so its id() cannot be reused by a new one.
_READY: dict[int, sqlite3.Connection] = {}


def _conn(game: Game) -> sqlite3.Connection:
    conn = game.db.conn
    if _READY.get(id(conn)) is not conn:
        conn.executescript(_SCHEMA)
        _READY[id(conn)] = conn
    return conn


def _fresh(season: int) -> dict[str, Any]:
    return {"season": season, "started": False, "maps": True, "difficulty": 0, "highest": 0, "rooms": {}, "marked": {},
            "players": {}}


def load(game: Game, club_id: str, season: int) -> dict[str, Any]:
    row = _conn(game).execute("SELECT data FROM expedition WHERE club_id=? AND season=?", (club_id, season)).fetchone()
    return json.loads(row[0]) if row else _fresh(season)


def store(game: Game, club_id: str, st: dict[str, Any]) -> None:
    _conn(game).execute(
        "INSERT INTO expedition(club_id, season, data) VALUES (?,?,?) ON CONFLICT(club_id, season) DO UPDATE SET "
        "data=excluded.data", (club_id, st["season"], json.dumps(st, separators=(",", ":"))))


def player_state(st: dict[str, Any], pid: str) -> dict[str, Any]:
    ps = st["players"].setdefault(pid, {})
    for k, v in (("xp", 0), ("milestones", []), ("chests", []), ("pending", []),
                 ("units_day", 0), ("units", []), ("placed", {}), ("damage", {})):
        ps.setdefault(k, v)
    return ps


def _sync_season_points(player: pb.Player, ps: dict[str, Any]) -> bool:
    """The milestone item counts this season's XP only (the client compares it with the milestones); it restarts
    at 0 every season. Returns True if the player changed."""
    have = item_count(player, MILESTONE_ITEM)
    if have > ps["xp"]:
        consume_item(player, MILESTONE_ITEM, have - ps["xp"])
    elif have < ps["xp"]:
        grant_item(player, MILESTONE_ITEM, ps["xp"] - have)
    return have != ps["xp"]


def room_state(st: dict[str, Any], floor: int, index: int) -> dict[str, Any]:
    return st["rooms"].setdefault(str(floor), {}).setdefault(str(index), {})


def _room_state_ro(st: dict[str, Any], floor: int, index: int) -> dict[str, Any]:
    return st["rooms"].get(str(floor), {}).get(str(index), {})


def _adjacent(r: Room, done: set[tuple[int, int]]) -> bool:
    return any((r.x + dx, r.y + dy) in done for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))


def completed(st: dict[str, Any], floor: int) -> set[tuple[int, int]]:
    """Completed cells: the entrance, explicitly completed rooms, and empty/treasure rooms reached from them."""
    board = floor_board(st, floor)
    done = {ENTRANCE}
    for r in board.rooms:
        if _room_state_ro(st, floor, r.index).get("done"):
            done.add((r.x, r.y))
    changed = True
    while changed:
        changed = False
        for r in board.rooms:
            if r.type in (EMPTY, CHEST) and (r.x, r.y) not in done and _adjacent(r, done):
                done.add((r.x, r.y))
                changed = True
    return done


def route(on: Floor, done: set[tuple[int, int]], goals: list[Room],
          blocked: frozenset[int] = frozenset()) -> tuple[Room, list[Room]] | None:
    """The cheapest way from the completed cells to the nearest of `goals`: (that goal, the rooms on the way not
    completed yet, the goal last). A battle, beacon or boss room costs one, an empty or treasure room nothing (it
    opens with its neighbour); ties go to fewer cells, then to cell order. Nothing leads past a boss room or through
    `blocked` room indexes. None when no goal can be reached (completed goals do not count)."""
    import heapq

    cells = {(r.x, r.y): r for r in on.rooms}
    ends = {(g.x, g.y) for g in goals} - done
    best: dict[tuple[int, int], tuple[int, int]] = {c: (0, 0) for c in done}
    prev: dict[tuple[int, int], tuple[int, int]] = {}
    heap = [(0, 0, c[1], c[0]) for c in done]
    heapq.heapify(heap)
    while heap:
        cost, n, y, x = heapq.heappop(heap)
        cur = (x, y)
        if cur in ends:
            path = [cur]
            while prev[path[-1]] not in done:
                path.append(prev[path[-1]])
            return cells[cur], [cells[c] for c in reversed(path)]
        if (cost, n) > best[cur]:
            continue
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nxt = (x + dx, y + dy)
            r = cells.get(nxt)
            if r is None or nxt in done or r.index in blocked or (r.type == BOSS and nxt not in ends):
                continue
            step = (cost + (0 if r.type in (EMPTY, CHEST) else 1), n + 1)
            if nxt not in best or step < best[nxt]:
                best[nxt], prev[nxt] = step, cur
                heapq.heappush(heap, (*step, nxt[1], nxt[0]))
    return None


def visibility(r: Room, done: set[tuple[int, int]]) -> int:
    if (r.x, r.y) in done:
        return pb.COMPLETED
    return pb.UNLOCKED if _adjacent(r, done) else pb.LOCKED


def beacon_of(on: Floor, r: Room) -> str:
    """The Beacon a deploy room lights: the map's, else the floor's deploy rooms take BEACONS in room order (estimate)."""
    if r.beacon:
        return r.beacon
    deploys = [d.index for d in on.rooms if d.type == DEPLOY]
    return BEACONS[deploys.index(r.index) % len(BEACONS)][0]


def active_beacons(st: dict[str, Any], floor: int) -> list[str]:
    """The Beacons burning on a floor: one per deploy room not completed yet (locked ones too, as the client counts)."""
    done = completed(st, floor)
    return [beacon_of(floor_board(st, floor), r) for r in floor_board(st, floor).rooms if r.type == DEPLOY and (r.x, r.y) not in done]


def boss_mutators(st: dict[str, Any], floor: int) -> list[int]:
    """The floor boss battle's mutators: Power of the Deep, the boss's own, one per burning Beacon."""
    beacons = dict(BEACONS)
    return [POWER_OF_THE_DEEP, BOSS_MUTATORS[boss_of(int(st["season"]), floor)[0]],
            *(beacons[b] for b in active_beacons(st, floor))]


def boss_aura_keys(st: dict[str, Any], floor: int) -> list[str]:
    """The auras of boss_mutators (gamedata aura name keys without _NAME), in the same order."""
    return ["EXPEDITION_BOSS_AURA", f"EXPEDITION_BOSS_{boss_of(int(st['season']), floor)[0]}",
            *(f"EXPEDITION_BEACON_{b}" for b in active_beacons(st, floor))]


def boss_auras(game: Game, st: dict[str, Any], floor: int) -> list[int]:
    """The gamedata aura ids of the boss battle's mutators (boss_aura_keys): the battle start's active_auras, which
    the client shows in the battle's mutator widget (lit) and leaves out of the hand's aura lists."""
    return [int(_aura(game, k)["id"]) for k in boss_aura_keys(st, floor)]


def spent_beacon_auras(game: Game, st: dict[str, Any], floor: int) -> list[int]:
    """The Beacon auras of the floor's completed beacon chambers, in room order: the battle start's inactive_auras,
    shown dimmed in the same widget (estimate: the client's widget takes active then inactive auras; which beacons
    the original listed as inactive is not known)."""
    done = completed(st, floor)
    return [int(_aura(game, f"EXPEDITION_BEACON_{beacon_of(floor_board(st, floor), r)}")["id"])
            for r in floor_board(st, floor).rooms if r.type == DEPLOY and (r.x, r.y) in done]


def _aura(game: Game, key: str) -> dict[str, Any]:
    """The gamedata aura row named <key>_NAME (EXPEDITION_BEACON_OFFENSE, ...)."""
    name = key if key.endswith("_NAME") else f"{key}_NAME"
    return next(a for a in game.gamedata.table("aura") if a.get("auraNameLocKey") == name)


@dataclass(frozen=True)
class Destined:
    recommendation: int  # gamedata unitRecommendation id
    mutator: int  # its grantMutator
    units: list[int]  # every character the recommendation's unit filter takes


def destined_categories(game: Game, recommendation: int) -> list[int]:
    """The unit categories of a recommendation's unit filter."""
    rec = game.gamedata.by_id("unitRecommendation")[recommendation]
    restriction = game.gamedata.by_id("battleRestriction")[rec["unitRestriction"]]
    return list((restriction.get("unitFilter") or {}).get("categories") or [])


def destined_explorers(game: Game, difficulty: int, floor: int) -> Destined | None:
    """The Destined Explorers of a floor (DESTINED), None where there are none."""
    tiers = DESTINED[difficulty] if 0 <= difficulty < len(DESTINED) else ()
    if floor >= len(tiers):
        return None
    cats = {c["nameKey"]: c["id"] for c in game.gamedata.table("unitCategory")}
    want = {cats[f"UNIT_CATEGORY_{k}"] for k in tiers[floor]}
    for rec in game.gamedata.table("unitRecommendation"):
        if set(destined_categories(game, rec["id"])) == want:
            units = [u["id"] for u in game.gamedata.table("unit") if want & set(u.get("categories") or [])
                     and u.get("obtainable", True)]
            return Destined(rec["id"], int(rec["grantMutator"]), units)
    return None


def floor_progress(st: dict[str, Any], floor: int) -> float:
    board = floor_board(st, floor)
    done = completed(st, floor)
    return sum(1 for r in board.rooms if (r.x, r.y) in done) / max(1, len(board.rooms))


# =====================================================================================
# Server-played members (AI_* constants above)
# =====================================================================================


def season_end(game: Game, st: dict[str, Any]) -> int:
    origin = int(_const(game, "clubDungeonStartTimestamp", DEFAULT_ORIGIN))
    return origin + (int(st["season"]) + 1) * season_length(game)


def _ai_visits(club_id: str, season: int, pid: str, start: int, after: int, upto: int) -> list[int]:
    """The game times in (after, upto] a server-played member looks at the expedition: every period (seeded per member
    and season, AI_VISIT_S), each visit up to a quarter period early or late, the first AI_FIRST_VISIT_S after the
    club started. Fixed times, so stepping through a season and one long catch-up see the same visits."""
    rng = _rng("exp-ai-visits", club_id, season, pid)
    period, first = rng.randint(*AI_VISIT_S), start + rng.randint(*AI_FIRST_VISIT_S)
    out = []
    for k in range(max(0, (after - first) // period - 1), max(0, (upto - first) // period + 2)):
        t = first + k * period + _rng("exp-ai-visit", club_id, season, pid, k).randint(-period // 4, period // 4)
        if after < t <= upto:
            out.append(t)
    return out


def _ai_energy(game: Game, player: pb.Player, ps: dict[str, Any], st: dict[str, Any], t: int) -> tuple[int, int]:
    """A server-played member's expedition energy at `t` and the time its next regeneration counts from: the start
    count when the club started (as a player gets it, above the cap too), regenerated as the gamedata says (amount
    per frequency, only up to the member's level cap; a tick not completed yet keeps counting)."""
    item = energy_item(game)
    e, at = ps.get("ai_energy") or (int(_const(game, "expeditionStartEnergyCount", 24)), int(st["started_at"]))
    ec = energy.constants_for(game.gamedata, item) or {}
    freq, amount = int(ec.get("generatedFrequencySeconds") or 0), int(ec.get("generatedAmount") or 0)
    cap = energy.regen_cap(game.gamedata, player, item) or int(_const(game, "expeditionStartEnergyCount", 24))
    if e >= cap or freq <= 0 or amount <= 0:
        return int(e), t  # nothing regenerates at the cap: the count starts again once energy is spent
    ticks = max(0, t - at) // freq
    e, at = e + ticks * amount, at + ticks * freq
    return (int(cap), t) if e >= cap else (int(e), int(at))


def _ai_open(st: dict[str, Any], floor: int, r: Room, done: set[tuple[int, int]]) -> bool:
    """A room the server-played members still work on: not completed, and a boss above AI_BOSS_FLOOR."""
    if (r.x, r.y) in done:
        return False
    return r.type != BOSS or float(_room_state_ro(st, floor, r.index).get("health", 1.0)) > AI_BOSS_FLOOR + 1e-9


def _nearest_step(st: dict[str, Any], floor: int, goals: list[Room],
                  blocked: frozenset[tuple[int, int]]) -> Room | None:
    """The room to work on now toward the nearest of `goals` the members still work on (route)."""
    done = completed(st, floor)
    way = route(floor_board(st, floor), done, [g for g in goals if _ai_open(st, floor, g, done)],
                frozenset(i for f, i in blocked if f == floor))
    return way[1][0] if way else None


def ai_target(game: Game, st: dict[str, Any], now: int, blocked: frozenset[tuple[int, int]] = frozenset()) -> tuple[int, Room] | None:
    """Where the server-played members fight next: toward the club's marked rooms (the nearest one; the newest floor
    first; a completed, unreachable or finished room counts as no mark), else on the newest floor along the cheapest
    way to its boss (down to AI_BOSS_FLOOR), then its beacon chambers, then its other battle rooms; once the newest
    floor has nothing left for them, the floors below it the same way, newest first, so the club finishes the board
    without marks. `blocked`: (floor, room index) this member cannot take now (it has no characters left that the room takes).
    (floor, room) or None."""
    top = unlocked_floor(game, st, now)
    for f in range(top, -1, -1):
        board = floor_board(st, f)
        marks = [r for x, y in st["marked"].get(str(f), []) if (r := board.at(int(x), int(y))) is not None]
        if (step := _nearest_step(st, f, marks, blocked)) is not None:
            return f, step
    for f in range(top, -1, -1):
        rooms = floor_board(st, f).rooms
        for kinds in ((BOSS,), (DEPLOY,), (BATTLE,)):
            if (step := _nearest_step(st, f, [r for r in rooms if r.type in kinds], blocked)) is not None:
                return f, step
    return None


def _new_day(ps: dict[str, Any], now: int) -> None:
    """The characters a member used today (`units`) and how many it placed in each beacon chamber (`placed`), empty again
    once the day is over."""
    if ps["units_day"] != day_start(now):
        ps["units_day"], ps["units"], ps["placed"] = day_start(now), [], {}


def _placed(ps: dict[str, Any], floor: int, r: Room, now: int) -> int:
    return int(ps.get("placed", {}).get(f"{floor}:{r.index}", 0)) if ps["units_day"] == day_start(now) else 0


def _place(ps: dict[str, Any], rs: dict[str, Any], floor: int, r: Room, units: list[int], power: int, now: int) -> None:
    ps.setdefault("placed", {})[f"{floor}:{r.index}"] = _placed(ps, floor, r, now) + len(units)
    ps["units"].extend(units)
    rs["score"] = int(rs.get("score", 0)) + power


def _ai_free_units(ps: dict[str, Any], player: pb.Player, t: int) -> list[pb.Unit]:
    """The member's characters not used in the expedition today, strongest first."""
    _new_day(ps, t)
    used = set(ps["units"])
    return sorted((u for u in player.unit_inventory if u.definition_id not in used),
                  key=lambda u: (-u.power_rating, u.definition_id))


def _ai_deploy(game: Game, st: dict[str, Any], floor: int, r: Room, ps: dict[str, Any], player: pb.Player,
               t: int) -> bool:
    """Assign the member's strongest unused characters that beacon chamber `r` takes, up to DEPLOY_MAX_UNITS a day, until
    its target is reached. False if it assigned nobody."""
    difficulty = int(st["difficulty"])
    target, rs = deploy_target(game, st, floor, r), room_state(st, floor, r.index)
    scores, rule = collection_power.scores_for(game.gamedata), room_rule(game.gamedata, difficulty, r)
    picked: list[int] = []
    power, places = 0, DEPLOY_MAX_UNITS - _placed(ps, floor, r, t)
    for u in _ai_free_units(ps, player, t):
        if int(rs.get("score", 0)) + power >= target or len(picked) >= places:
            break
        if not rule or battle_restrictions.restriction_problem(game.gamedata, rule, [u]) is None:
            picked.append(u.definition_id)
            power += scores.unit(u)
    if not picked:
        return False
    _place(ps, rs, floor, r, picked, power, t)
    ps["xp"] += int(power * float(_const(game, "expeditionPointsPerDeployPower", 0.0125)))
    if rs["score"] >= target:
        rs["done"] = True
    return True


def _ai_battle(game: Game, st: dict[str, Any], floor: int, r: Room, pid: str, ps: dict[str, Any], squad: list[pb.Unit],
               rng: random.Random) -> None:
    """One battle of the member in room `r` with `squad` against the floor's enemies. A battle room battle is won with a
    logistic chance on the strength ratio (BATTLE_XP, else LOSS_XP); a boss loses AI_BOSS_SHARE x ratio of its health,
    never below AI_BOSS_FLOOR (BATTLE_XP, the damage on the boss leaderboard)."""
    difficulty = int(st["difficulty"])
    scores = collection_power.scores_for(game.gamedata)
    ratio = sum(scores.unit(u) for u in squad) / max(1, _ref_score(game, difficulty, floor) * AI_SQUAD)
    if game.settings.toggles.expedition_battle_unit_cooldown:
        ps["units"].extend(u.definition_id for u in squad)
    rs = room_state(st, floor, r.index)
    if r.type == BOSS:
        pct = float(rs.get("health", 1.0))
        dealt = min(pct - AI_BOSS_FLOOR, AI_BOSS_SHARE * ratio * rng.uniform(0.7, 1.3))
        if dealt <= 0:
            return
        rs["health"] = pct - dealt
        key = f"{floor}:{r.x}:{r.y}"
        hp = boss_unit(game, int(st["season"]), difficulty, floor).health
        ps["damage"][key] = int(ps["damage"].get(key, 0)) + round(dealt * hp)
        ps["xp"] += BATTLE_XP
        return
    won = rs.setdefault("battles", [])
    battle = next(b for b in range(r.battles) if b not in won)
    if rng.random() < 1 / (1 + math.exp(-AI_WIN_SLOPE * (ratio - 1))):
        won.append(battle)
        rs.setdefault("by", {})[str(battle)] = pid
        ps["xp"] += BATTLE_XP
        if len(won) >= r.battles:
            rs["done"] = True
    else:
        ps["xp"] += LOSS_XP


def _ai_visit(game: Game, club_id: str, st: dict[str, Any], pid: str, t: int) -> None:
    """A server-played member's visit at `t`: fill the beacon chambers on its way, fight with all its energy."""
    player = clubs.member_player(game, pid)
    if player is None or not player.unit_inventory:
        return
    ps, gd, difficulty = player_state(st, pid), game.gamedata, int(st["difficulty"])
    have, regen_from = _ai_energy(game, player, ps, st, t)
    blocked: frozenset[tuple[int, int]] = frozenset()
    done = 0
    while done < AI_MAX_ACTIONS and (target := ai_target(game, st, t, blocked)) is not None:
        floor, r = target
        if r.type == DEPLOY:
            if _ai_deploy(game, st, floor, r, ps, player, t):
                done += 1
            else:
                blocked |= {(floor, r.index)}
            continue
        free = _ai_free_units(ps, player, t)
        if have < ENERGY_COST or not free:
            break  # no energy, or every character used today: no squad to fight with (a player's is refused too)
        rule = room_rule(gd, difficulty, r)
        squad = battle_restrictions.pick_squad(gd, rule, free) if rule else free[:AI_SQUAD]
        if squad is None:  # nor for any other room with this rule
            blocked |= {(f, o.index) for f in range(NUM_FLOORS) for o in floor_board(st, f).rooms
                        if o.type == BATTLE and room_rule(gd, difficulty, o) == rule}
            continue
        have -= ENERGY_COST
        _ai_battle(game, st, floor, r, pid, ps, squad, _rng("exp-ai-battle", club_id, st["season"], pid, t, done))
        done += 1
    ps["ai_energy"] = [have, regen_from]


def advance(game: Game, club_id: str, st: dict[str, Any], upto: int) -> bool:
    """Play the server-played members' visits up to `upto` (game time; at most the season's end) in time order.
    Returns True if anything was played (the state needs storing)."""
    if not st["started"]:
        return False
    members = clubs.server_played_members(game, club_id)
    after, upto = int(st.get("ai_at") or st["started_at"]), min(upto, season_end(game, st))
    if not members or upto <= after:
        return False
    season, start = int(st["season"]), int(st["started_at"])
    visits = sorted((t, pid) for pid in members for t in _ai_visits(club_id, season, pid, start, after, upto))
    for t, pid in visits:
        _ai_visit(game, club_id, st, pid, t)
    st["ai_at"] = upto  # also without visits: how far the state is played is part of the state
    return True


# =====================================================================================
# Response builders
# =====================================================================================


def definition(game: Game, now: int, st: dict[str, Any] | None = None) -> pb.ExpeditionDefinition:
    season, start, end = season_of(game, now)
    d = pb.ExpeditionDefinition(name="CLUB_EXPEDITION_NAME", subtitle="CLUB_EXPEDITION_NAME",
                                description="EXPEDITION_INFO", start_time=start, end_time=end,
                                info_key="EXPEDITION_INFO", season_id=season_id(season))
    for i in range(len(TIERS)):
        d.difficulty_levels.add(num_floors=NUM_FLOORS, name_key=f"CLUB_EXPEDITION_TIER_{i + 1:02d}_NAME",
                                recommended_key=f"CLUB_EXPEDITION_TIER_{i + 1:02d}_RECOMMENDED",
                                description_key="EXPEDITION_INFO_TITLE")
    d.floor_unlock_times.extend(floor_unlock_times(game, st, now) if st is not None and st["started"]
                                else [start] * NUM_FLOORS)
    d.milestone_reward_table.CopyFrom(milestone_table(game, now, st, None))
    return d


def full_clear_xp(game: Game, st: dict[str, Any]) -> int:
    """The least Club Expedition XP a club earns by clearing every room of its board without losing a battle: every
    battle room's battles (BATTLE_XP each), each floor boss in one battle (BATTLE_XP + BOSS_KILL_XP) and every beacon
    chamber filled to its target (expeditionPointsPerDeployPower per point of deploy score; each deployment's XP is
    rounded down: DEPLOY_XP_KEPT is what is left of it at least)."""
    return _full_clear_xp(game.gamedata, int(st["difficulty"]), plan_of(st))


@cache
def _full_clear_xp(gd: Gamedata, difficulty: int, plan: Plan | None) -> int:
    rate = float(gd.single("constants").get("expeditionPointsPerDeployPower") or 0.0125)
    xp = 0
    for f in range(NUM_FLOORS):
        rooms = plan_board(plan, f).rooms
        xp += sum(r.battles for r in rooms) * BATTLE_XP
        xp += sum(r.type == BOSS for r in rooms) * (BATTLE_XP + BOSS_KILL_XP)
        xp += sum(int(_deploy_target(gd, difficulty, f, plan, r) * rate * DEPLOY_XP_KEPT) for r in rooms if r.type == DEPLOY)
    return xp


def club_milestone_items(difficulty: int) -> tuple[tuple[int, int], ...]:
    """What each club milestone of a tier gives, in order (CLUB_MILESTONES)."""
    tier = min(max(difficulty, 0), len(TIERS) - 1) + 1
    if tier >= CHART_TIER:
        return CLUB_MILESTONES[tier]
    return tuple((item, _round(n * tier / CHART_TIER) if item in SCALED_BELOW_CHART else n)
                 for item, n in CLUB_MILESTONES[CHART_TIER])


def _milestone_needs(gd: Gamedata, difficulty: int, plan: Plan | None) -> list[int]:
    """The club XP each club milestone of a tier needs (CLUB_MILESTONES_KNOWN and the constants after it)."""
    known, later = CLUB_MILESTONES_KNOWN, len(club_milestone_items(difficulty)) - len(CLUB_MILESTONES_KNOWN)
    last = min(CLUB_MILESTONE_LAST * _full_clear_xp(gd, difficulty, plan), known[-1] + CLUB_MILESTONE_PACE * later)
    return [*known, *(int(known[-1] + (last - known[-1]) * i / later) // CLUB_MILESTONE_STEP * CLUB_MILESTONE_STEP
                      for i in range(1, later + 1))]


def club_milestones(game: Game, st: dict[str, Any]) -> list[tuple[int, list[tuple[int, int]], str]]:
    """The club milestones of an expedition: (club XP needed, items, background image)."""
    difficulty = int(st["difficulty"])
    needs = _milestone_needs(game.gamedata, difficulty, plan_of(st))
    return [(need, [item], MILESTONE_ART[item[0]])
            for need, item in zip(needs, club_milestone_items(difficulty), strict=True)]


def milestone_table(game: Game, now: int, st: dict[str, Any] | None, ps: dict[str, Any] | None,
                    club_xp: int = 0) -> pb.EventMilestoneRewardTable:
    season, _, end = season_of(game, now)
    t = pb.EventMilestoneRewardTable(milestone_point_item_id=MILESTONE_ITEM, name="MILESTONE_CLUB_EXPEDITION_REWARD_NAME",
                                     description="MILESTONE_CLUB_EXPEDITION_REWARD_DESC", id=milestone_table_id(season),
                                     expiration_timestamp=end)
    claimed = set(ps["milestones"]) if ps else set()
    for i, (need, items, image) in enumerate(club_milestones(game, st or _fresh(season))):
        r = t.club_rewards.add(id=i, required_value=need, claimed=i in claimed, background_image=image)
        for item, n in items:
            r.items.add(item_id=item, count_min=n, count_max=n, guaranteed=True)
    return t


def member_xp(game: Game, club_id: str, st: dict[str, Any], now: int) -> list[tuple[int, str]]:
    """(this season's Club Expedition XP, player) of every club member: what each earned, the server-played members
    included (advance())."""
    return [(int(st["players"].get(m.public_id, {}).get("xp", 0)), m.public_id)
            for m in clubs.club_members(game, club_id)]


def club_xp(game: Game, club_id: str, st: dict[str, Any], now: int) -> int:
    return sum(x for x, _ in member_xp(game, club_id, st, now))


def pending_reward(st: dict[str, Any], p: dict[str, Any]) -> pb.PendingRaidReward:
    """A floor boss / treasure room chest. tier_index is the chest's 0-based floor: the client titles an expedition
    chest (source != RAID) with its title_key formatted with tier_index + 1 ("FLOOR {0} COMPLETE")."""
    floor_chest = p["kind"] == "floor"
    return pb.PendingRaidReward(
        id=p["id"], raid_title_key="CLUB_EXPEDITION_NAME",
        reward_model=FLOOR_CHEST_MODEL if floor_chest else CHEST_MODEL, tier_index=int(p["floor"]),
        raid_id=season_id(st["season"]), cinematic_environment=REWARD_ENVIRONMENT, source=pb.EXPEDITION,
        title_key="EXPEDITION_FLOOR_COMPLETE_CHEST_TITLE" if floor_chest else "EXPEDITION_CHEST_REWARD")


def unit_status(ps: dict[str, Any], now: int) -> pb.ExpeditionUnitStatus:
    units = ps["units"] if ps["units_day"] == day_start(now) else []
    return pb.ExpeditionUnitStatus(consumed_units=units, refresh_time=day_end(now))


def status(game: Game, st: dict[str, Any], pid: str, now: int, club_id: str = "") -> pb.ExpeditionStatus:
    season, _, end = season_of(game, now)
    ps = player_state(st, pid)
    points = club_xp(game, club_id, st, now) if club_id else 0
    s = pb.ExpeditionStatus(difficulty=int(st["difficulty"]), started=bool(st["started"]),
                            highest_unlocked_floor=unlocked_floor(game, st, now))
    s.unit_status.CopyFrom(unit_status(ps, now))
    s.bonus_loot.extend(festivals.bonus_loot(now))  # festival coins in boss / treasure chests
    s.pending_rewards.extend(pending_reward(st, p) for p in ps["pending"])
    if st["started"]:
        s.floor_progress.extend(floor_progress(st, f) for f in range(NUM_FLOORS))
        s.floor_ids.extend(floor_id(season, int(st["difficulty"]), f) for f in range(NUM_FLOORS))
    else:
        s.floor_progress.extend([0.0] * NUM_FLOORS)
    s.milestone_reward_table.CopyFrom(milestone_table(game, now, st, ps))
    ms = s.milestone_reward_status
    ms.reward_table_id, ms.milestone_point_item_id, ms.expiration_timestamp = milestone_table_id(season), MILESTONE_ITEM, end
    ms.stamped_public_club_id, ms.club_points = club_id, points
    for i, (need, _, _) in enumerate(club_milestones(game, st)):
        ms.club_rewards.add(id=i, required_value=need, claimed=i in ps["milestones"])
    return s


def layout(st: dict[str, Any], pid: str, floor: int) -> pb.ExpeditionFloorLayout:
    board = floor_board(st, floor)
    done = completed(st, floor)
    out = pb.ExpeditionFloorLayout(floor_num=floor)
    for r in board.rooms:
        out.rooms.add(x=r.x, y=r.y, type=r.type, visibility=visibility(r, done), index=r.index)
    out.props.extend(board.props)
    out.chest_rooms_with_pending_rewards.extend(_unclaimed_chests(st, pid, floor, done))
    return out


def _unclaimed_chests(st: dict[str, Any], pid: str, floor: int, done: set[tuple[int, int]]) -> list[int]:
    claimed = set(player_state(st, pid)["chests"])
    return [r.index for r in floor_board(st, floor).rooms
            if r.type == CHEST and (r.x, r.y) in done and f"{floor}:{r.index}" not in claimed]


def _preview(u: pb.BattleLib_Bootstrap.Unit, boss: bool = False) -> pb.EnemyUnitPreview:
    return pb.EnemyUnitPreview(content_id=u.definition_id, icon=u.icon, range=u.attack_range, name_key=u.name_key,
                               categories=list(u.category_ids), unit_type=bb.UNIT_TYPE["BOSS"] if boss else 0,
                               unit_health=int(u.health))


def _hero_preview(game: Game, uid: int, level: int, rarity: int, gear: int) -> pb.EnemyUnitPreview:
    u = game.gamedata.by_id("unit")[uid]
    hp = bb.unit_stats(game.gamedata, u, level, rarity, gear)["health"]
    return pb.EnemyUnitPreview(content_id=uid, icon=u.get("icon", ""), range=float(int(u.get("attackRange", 1))),
                               name_key=u.get("nameKey", ""), categories=u.get("categories", []), unit_health=int(hp))


def room_info(game: Game, st: dict[str, Any], pid: str, floor: int, r: Room, now: int) -> pb.ExpeditionGetRoomInfoResponse:
    season = int(st["season"])
    difficulty = int(st["difficulty"])
    done = completed(st, floor)
    rs = _room_state_ro(st, floor, r.index)
    res = pb.ExpeditionGetRoomInfoResponse(level=floor, visibility=visibility(r, done))
    level, rarity, gear = enemy_stats(difficulty, floor)
    available = res.visibility == pb.UNLOCKED
    if r.type == BATTLE:
        room = res.battle_room
        room.x, room.y, room.index = r.x, r.y, r.index
        room.battle_restriction = room_rule(game.gamedata, difficulty, r)
        room.battle_room_str_key = room_title(room.battle_restriction, r)
        room.energy_cost, room.energy_item = ENERGY_COST, energy_item(game)
        minions = {u.definition_id: u for u in _minions()}
        won = rs.get("battles", [])
        for b in range(r.battles):
            eb = room.battles.add(available_to_join=available and b not in won, completed=b in won,
                                  enemy_label_str_key=EXP_BATTLE_LABEL)
            # one preview per enemy with its battle state at the same index: the client reads both lists side by side
            # (unit_battle_states[i] for every unit_previews[i]; a shorter list threw and the battle chamber never
            # opened)
            for i, eid in enumerate(battle_enemies(game.gamedata, season, difficulty, floor, r.index, b)):
                eb.unit_previews.append(_preview(minions[eid]) if eid in minions
                                        else _hero_preview(game, eid, level, rarity, gear))
                eb.unit_battle_states.add(definition_id=eid, is_enemy=True, is_alive=b not in won,
                                          health_percent=0.0 if b in won else 1.0, battle_index=i)
            eb.unit_stat_overrides.CopyFrom(pb.UnitStatOverride(level=level, rarity=rarity, gear_tier=gear))
            by = rs.get("by", {}).get(str(b))
            if b in won and by:
                eb.completed_player.CopyFrom(clubs.member_profile(game, by))
    elif r.type == DEPLOY:
        room = res.deploy_room
        room.x, room.y, room.index = r.x, r.y, r.index
        room.power_target = deploy_target(game, st, floor, r)
        room.score = int(rs.get("score", 0))
        room.requirement = room_rule(game.gamedata, difficulty, r)
        room.description_key = "CLUB_EXPEDITION_DEPLOY_ROOM_NAME"
        room.image_path = DEPLOY_IMAGE
        room.max_units = DEPLOY_MAX_UNITS
        room.num_previously_deployed_units = _placed(player_state(st, pid), floor, r, now)
        room.mutator_description_key = _aura(game, f"EXPEDITION_BEACON_{beacon_of(floor_board(st, floor), r)}")["auraDescriptionLocKey"]
    elif r.type == CHEST:
        res.chest_room.x, res.chest_room.y, res.chest_room.index = r.x, r.y, r.index
    elif r.type == BOSS:
        room = res.boss_room
        boss = boss_unit(game, season, difficulty, floor)
        pct = float(rs.get("health", 1.0))
        room.x, room.y, room.index = r.x, r.y, r.index
        room.health_percent = pct
        room.health = round(boss.health * pct)
        room.image_path = BOSS_IMAGE
        room.battle_room_str_key = "EXPEDITION_NO_REQUIREMENT_ROOMS"
        room.available_to_join = available
        room.energy_cost, room.energy_item = ENERGY_COST, energy_item(game)
        room.boss_unit_id = boss.definition_id
        if (destined := destined_explorers(game, difficulty, floor)) is not None:
            room.recommended_units = destined.recommendation
        for key in boss_aura_keys(st, floor):
            a = _aura(game, key)
            room.active_mutators.add(icon=a.get("assetId", ""), name_key=a["auraNameLocKey"],
                                     desc_key=a["auraDescriptionLocKey"], units=[boss.definition_id])
    else:
        res.empty_room.x, res.empty_room.y = r.x, r.y
    return res


# =====================================================================================
# Context helpers
# =====================================================================================


@dataclass
class Ctx:
    game: Game
    club_id: str
    st: dict[str, Any]
    ps: dict[str, Any]
    now: int


def _ctx(session: Session, require: bool = True) -> Ctx | None:
    """The caller's expedition (season state of their club). None (or NO_CLUB) for clubless players."""
    game, player, now = session.game, session.player, _now()
    if require:
        club_id = clubs.require_club(session).club.id
    else:
        m = clubs.membership(game, player.id)
        if m is None:
            return None
        club_id = m.club_id
    season, _, _ = season_of(game, now)
    st = load(game, club_id, season)
    if advance(game, club_id, st, now):
        store(game, club_id, st)
    ps = player_state(st, player.id)
    if _sync_season_points(player, ps):
        session.save()
    return Ctx(game, club_id, st, ps, now)


def _save(session: Session, c: Ctx) -> None:
    store(c.game, c.club_id, c.st)
    session.save()


def _require_started(c: Ctx) -> None:
    if not c.st["started"]:
        raise RpcError(pb.BAD_REQUEST, "the club has not started this season's expedition")


def _floor(c: Ctx, floor: int) -> Floor:
    if not 0 <= floor < NUM_FLOORS:
        raise RpcError(pb.NOT_FOUND, f"no floor {floor}")
    if floor > unlocked_floor(c.game, c.st, c.now):
        raise RpcError(pb.BAD_REQUEST, f"floor {floor} is locked")
    return floor_board(c.st, floor)


def _room(c: Ctx, floor: int, x: int, y: int) -> Room:
    r = _floor(c, floor).at(x, y)
    if r is None:
        raise RpcError(pb.NOT_FOUND, f"no room at ({x},{y}) on floor {floor}")
    return r


def _add_xp(c: Ctx, player: pb.Player, xp: int, delta: Delta) -> None:
    """Club Expedition XP (the player's item and their share of the club total): shown in the delta."""
    if xp <= 0:
        return
    grant_item(player, MILESTONE_ITEM, xp)
    delta.add(MILESTONE_ITEM, xp)
    c.ps["xp"] += xp


def _add_pending(ps: dict[str, Any], kind: str, floor: int, index: int, items: list[tuple[int, int]]) -> dict[str, Any]:
    p = {"id": str(uuid.uuid4()), "kind": kind, "floor": floor, "room": index, "items": [list(i) for i in items]}
    ps["pending"].append(p)
    return p


def _begin(game: Game, club_id: str, st: dict[str, Any], player: pb.Player, difficulty: int, now: int) -> int:
    """The club starts this season's expedition at `difficulty`: a fresh board, the starting expedition energy for
    `player` (returned: how much was granted)."""
    st.update(started=True, started_at=now, difficulty=difficulty, highest=0, rooms={}, marked={}, maps=True,
              small=clubs.playing_members(game, club_id) < SMALL_CLUB)
    item = energy_item(game)
    return energy.grant(game.gamedata, player, item, int(_const(game, "expeditionStartEnergyCount", 24)), now)


def _clear_floor(st: dict[str, Any], floor: int) -> Room:
    """Every battle / beacon room of `floor` and its boss done (the boss's health 0); the next floor reached.
    Returns the boss room."""
    boss = None
    for r in floor_board(st, floor).rooms:
        if r.type in (BATTLE, DEPLOY, BOSS):
            room_state(st, floor, r.index)["done"] = True
        if r.type == BOSS:
            room_state(st, floor, r.index)["health"] = 0.0
            boss = r
    assert boss is not None, f"floor {floor} has no boss room"
    st["highest"] = max(int(st["highest"]), min(floor + 1, NUM_FLOORS - 1))
    return boss


def _scenario_season(game: Game, club_id: str, player: pb.Player, difficulty: int, floor: int,
                     now: int) -> dict[str, Any]:
    """This season's expedition of the club, started at `difficulty` (if it was not) with every floor before `floor`
    cleared."""
    st = load(game, club_id, season_of(game, now)[0])
    if not st["started"] or int(st["difficulty"]) != difficulty:
        _begin(game, club_id, st, player, difficulty, now)
    for f in range(floor):
        _clear_floor(st, f)
    return st


def scenario_floor_chest(game: Game, club_id: str, player: pb.Player, difficulty: int, floor: int, now: int) -> None:
    """Quick-entry scenario (scenarios.py): the club's expedition at `difficulty` with `floor`'s boss just defeated
    by `player`: the floor chest waits (the floor select screen opens it), as club_expedition_battle_end leaves it."""
    st = _scenario_season(game, club_id, player, difficulty, floor, now)
    boss = _clear_floor(st, floor)
    _add_pending(player_state(st, player.id), "floor", floor, boss.index,
                 floor_rewards(difficulty, floor) + festivals.chest_coins(now, boss=True))
    store(game, club_id, st)


def scenario_members_progress(game: Game, club_id: str, player: pb.Player, difficulty: int, floor: int, hours: int,
                              now: int) -> int:
    """Quick-entry scenario (scenarios.py): the club's expedition at `difficulty`, the floors before `floor` cleared,
    started `hours` ago (not before this season's start) and played since by its server-played members (advance()).
    Returns how many battles they have won on `floor`."""
    st = _scenario_season(game, club_id, player, difficulty, floor, now)
    st["started_at"] = max(season_of(game, now)[1], now - hours * 3600)
    st.pop("ai_at", None)
    st["rooms"].pop(str(floor), None)  # a fresh floor: applying it again replays, it does not pile up
    for pid in clubs.server_played_members(game, club_id):
        st["players"].pop(pid, None)
    advance(game, club_id, st, now)
    store(game, club_id, st)
    return sum(len(rs.get("battles", [])) for rs in st["rooms"].get(str(floor), {}).values())


def scenario_treasure_room(game: Game, club_id: str, player: pb.Player, difficulty: int, floor: int,
                           now: int, spent: int = 0) -> int:
    """Quick-entry scenario (scenarios.py): the club's expedition at `difficulty` with the battle / beacon rooms on the
    shortest path from `floor`'s entrance to its nearest unclaimed treasure room done, so that room's chest waits to
    be opened on the board (claim_chest_room); the player's `spent` strongest units used in the expedition today (the
    squad select lists them with their cooldown). Returns the room index."""
    st = _scenario_season(game, club_id, player, difficulty, floor, now)
    ps = player_state(st, player.id)
    strongest = sorted(player.unit_inventory, key=lambda u: (-u.power_rating, u.definition_id))[:spent]
    _new_day(ps, now)
    ps["units"] = [u.definition_id for u in strongest]
    claimed = set(player_state(st, player.id)["chests"])
    done = completed(st, floor)
    chests = [r for r in floor_board(st, floor).rooms if r.type == CHEST and f"{floor}:{r.index}" not in claimed]
    reached = [r for r in chests if (r.x, r.y) in done]
    way = None if reached else route(floor_board(st, floor), done, chests)
    if not reached and way is None:
        raise ValueError(f"floor {floor + 1} has no treasure room left to open")
    if way is None:
        target = reached[0]
    else:
        target = way[0]
        for r in way[1]:
            if r.type in (BATTLE, DEPLOY):
                room_state(st, floor, r.index)["done"] = True
    store(game, club_id, st)
    return target.index


# =====================================================================================
# RPCs: definition / status / progress
# =====================================================================================


@rpc("get_expedition_definition", pb.ExpeditionDefinitionRequest)
async def get_expedition_definition(session: Session, req: pb.ExpeditionDefinitionRequest) -> pb.ExpeditionDefinitionResponse:
    c = _ctx(session, require=False)
    now = c.now if c else _now()
    res = pb.ExpeditionDefinitionResponse()
    res.definition.CopyFrom(definition(session.game, now, c.st if c is not None else None))
    # The status only once the club has started this season's expedition: the client takes "a status is present" for
    # "started" (with a status the floor screen shows ENTER FLOOR, else the difficulty selection). Sent before the
    # start, the floor screen offered ENTER FLOOR and get_floor_layout failed (2005), back to home.
    if c is not None and c.st["started"]:
        res.status.CopyFrom(status(c.game, c.st, session.player.id, now, c.club_id))
    return res


@rpc("get_expedition_status", pb.ExpeditionStatusRequest)
async def get_expedition_status(session: Session, req: pb.ExpeditionStatusRequest) -> pb.ExpeditionStatusResponse:
    """No status before the club has started this season's expedition (as get_expedition_definition): the floor
    screen re-reads it (replacing its context) and shows ENTER FLOOR for a
    present one. The client's service and home skip a missing one."""
    c = _ctx(session, require=False)
    if c is None or not c.st["started"]:
        return pb.ExpeditionStatusResponse()
    s = status(c.game, c.st, session.player.id, c.now, c.club_id)
    _save(session, c)
    return pb.ExpeditionStatusResponse(status=s)


@rpc("start_expedition", pb.StartExpeditionRequest)
async def start_expedition(session: Session, req: pb.StartExpeditionRequest) -> pb.StartExpeditionResponse:
    c = _ctx(session)
    assert c is not None
    if c.st["started"]:
        raise RpcError(pb.BAD_REQUEST, "the expedition has already started")
    if not 0 <= req.difficulty < len(TIERS):
        raise RpcError(pb.BAD_REQUEST, f"no difficulty {req.difficulty}")
    member = clubs.membership(c.game, session.player.id)
    # the client lets a co-leader pick the difficulty too (below co-leader it shows its "must be a club leader" text)
    if member is None or member.role not in (pb.LEADER_ROLE, pb.CO_LEADER_ROLE):
        raise RpcError(pb.UNAUTHORIZED, "only the club leader or a co-leader can start an expedition")
    player = session.player
    granted = _begin(c.game, c.club_id, c.st, player, int(req.difficulty), c.now)
    res = pb.StartExpeditionResponse()
    if granted:
        res.start_energy.items.add(id=energy_item(c.game), count=granted)
    res.status.CopyFrom(status(c.game, c.st, player.id, c.now, c.club_id))
    _save(session, c)
    return res


@rpc("get_expedition_progress", pb.ExpeditionProgressRequest)
async def get_expedition_progress(session: Session, req: pb.ExpeditionProgressRequest) -> pb.ExpeditionProgressResponse:
    c = _ctx(session, require=False)
    res = pb.ExpeditionProgressResponse()
    if c is None or not c.st["started"]:
        return res
    for f in range(unlocked_floor(c.game, c.st, c.now) + 1):
        done = completed(c.st, f)
        fp = res.floors.add(floor=f)
        # the client's room info groups these by room kind and has no text for empty rooms (inferred: the original
        # server listed only the rooms that count, battle, beacon, chest and boss)
        for r in floor_board(c.st, f).rooms:
            if r.type != pb.EMPTY:
                fp.rooms.add(room_type=r.type, visibility=visibility(r, done),
                             requirement=room_rule(c.game.gamedata, int(c.st["difficulty"]), r))
    return res


@rpc("get_unit_status", pb.GetExpeditionUnitStatusRequest)
async def get_unit_status(session: Session, req: pb.GetExpeditionUnitStatusRequest) -> pb.GetExpeditionUnitStatusResponse:
    c = _ctx(session, require=False)
    if c is None:
        return pb.GetExpeditionUnitStatusResponse(unit_status=pb.ExpeditionUnitStatus(refresh_time=day_end(_now())))
    return pb.GetExpeditionUnitStatusResponse(unit_status=unit_status(c.ps, c.now))


# =====================================================================================
# RPCs: board
# =====================================================================================


@rpc("get_floor_layout", pb.ExpeditionFloorLayoutRequest)
async def get_floor_layout(session: Session, req: pb.ExpeditionFloorLayoutRequest) -> pb.ExpeditionFloorLayoutResponse:
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    _floor(c, int(req.level))
    return pb.ExpeditionFloorLayoutResponse(layout=layout(c.st, session.player.id, int(req.level)))


@rpc("get_room_info", pb.ExpeditionGetRoomInfoRequest)
async def get_room_info(session: Session, req: pb.ExpeditionGetRoomInfoRequest) -> pb.ExpeditionGetRoomInfoResponse:
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    r = _room(c, int(req.level), req.x, req.y)
    return room_info(c.game, c.st, session.player.id, int(req.level), r, c.now)


@rpc("mark_room", pb.ExpeditionMarkRoomRequest)
async def mark_room(session: Session, req: pb.ExpeditionMarkRoomRequest) -> pb.ExpeditionMarkRoomResponse:
    """The leader's room markers for the club: the request carries the full new set for the floor."""
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    board = _floor(c, req.floor)
    if len(req.x) != len(req.y):
        raise RpcError(pb.BAD_REQUEST, "x and y differ in length")
    cells = [[x, y] for x, y in zip(req.x, req.y) if board.at(x, y) is not None]
    c.st["marked"][str(req.floor)] = cells
    store(c.game, c.club_id, c.st)
    return pb.ExpeditionMarkRoomResponse()


@rpc("get_marked_rooms", pb.ExpeditionGetMarkedRoomsRequest)
async def get_marked_rooms(session: Session, req: pb.ExpeditionGetMarkedRoomsRequest) -> pb.ExpeditionGetMarkedRoomsResponse:
    c = _ctx(session, require=False)
    res = pb.ExpeditionGetMarkedRoomsResponse()
    if c is None:
        return res
    for x, y in c.st["marked"].get(str(req.floor), []):
        res.x.append(x)
        res.y.append(y)
    return res


@rpc("claim_chest_room", pb.ExpeditionClaimChestRoomRequest)
async def claim_chest_room(session: Session, req: pb.ExpeditionClaimChestRoomRequest) -> pb.ExpeditionClaimChestRoomResponse:
    """Open a reached treasure room: its chest becomes a pending reward (claimed with claim_reward)."""
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    r = _room(c, req.floor, req.x, req.y)
    if r.type != CHEST:
        raise RpcError(pb.BAD_REQUEST, "not a treasure room")
    if r.index not in _unclaimed_chests(c.st, session.player.id, req.floor, completed(c.st, req.floor)):
        raise RpcError(pb.BAD_REQUEST, "no chest to claim in this room")
    c.ps["chests"].append(f"{req.floor}:{r.index}")
    p = _add_pending(c.ps, "chest", req.floor, r.index,
                     chest_rewards(int(c.st["difficulty"]), req.floor) + festivals.chest_coins(c.now, boss=False))
    res = pb.ExpeditionClaimChestRoomResponse(updated_layout=layout(c.st, session.player.id, req.floor))
    res.reward.CopyFrom(pending_reward(c.st, p))
    _save(session, c)
    return res


@rpc("claim_reward", pb.ExpeditionClaimRewardRequest)
async def claim_reward(session: Session, req: pb.ExpeditionClaimRewardRequest) -> pb.ExpeditionClaimRewardResponse:
    c = _ctx(session)
    assert c is not None
    p = next((x for x in c.ps["pending"] if x["id"] == req.id), None)
    if p is None:
        raise RpcError(pb.NOT_FOUND, f"no expedition reward {req.id}")
    delta = Delta()
    grant_rewards(c.game.gamedata, session.player, [(int(i), int(n)) for i, n in p["items"]], delta, c.now)
    c.ps["pending"] = [x for x in c.ps["pending"] if x["id"] != req.id]
    season, start, _ = season_of(c.game, c.now)
    _save(session, c)
    return pb.ExpeditionClaimRewardResponse(
        inv_delta=delta.to_proto(), difficulty=int(c.st["difficulty"]), season_id=season_id(season),
        floor_id=floor_id(season, int(c.st["difficulty"]), int(p["floor"])), room_index=int(p["room"]),
        season_start_time=start)


@rpc("deploy_units", pb.ExpeditionDeployUnitsRequest)
async def deploy_units(session: Session, req: pb.ExpeditionDeployUnitsRequest) -> pb.ExpeditionDeployUnitsResponse:
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    player = session.player
    r = _room(c, req.floor, req.x, req.y)
    if r.type != DEPLOY:
        raise RpcError(pb.BAD_REQUEST, "not a deploy room")
    if visibility(r, completed(c.st, req.floor)) != pb.UNLOCKED:
        raise RpcError(pb.BAD_REQUEST, "this deploy room is not open")
    rs = room_state(c.st, req.floor, r.index)
    _new_day(c.ps, c.now)
    units = list(dict.fromkeys(req.units))
    owned = {u.definition_id: u for u in player.unit_inventory}
    if not units or any(u not in owned for u in units):
        raise RpcError(pb.BAD_REQUEST, "deploy needs units the player owns")
    if any(u in c.ps["units"] for u in units):
        raise RpcError(pb.BAD_REQUEST, "a unit was already deployed today")
    if rule := room_rule(c.game.gamedata, int(c.st["difficulty"]), r):
        if problem := battle_restrictions.restriction_problem(c.game.gamedata, rule, [owned[u] for u in units]):
            raise RpcError(pb.BAD_REQUEST, f"beacon chamber: {problem}")
    if _placed(c.ps, req.floor, r, c.now) + len(units) > DEPLOY_MAX_UNITS:
        raise RpcError(pb.BAD_REQUEST, "too many units for this room today")
    power = deploy_score(c.game, [owned[u] for u in units])
    _place(c.ps, rs, req.floor, r, units, power, c.now)
    changed = False
    if rs["score"] >= deploy_target(c.game, c.st, req.floor, r):
        rs["done"] = changed = True
    delta = Delta()
    _add_xp(c, player, int(power * float(_const(c.game, "expeditionPointsPerDeployPower", 0.0125))), delta)
    res = pb.ExpeditionDeployUnitsResponse(updated_score=rs["score"], layout_changed=changed,
                                           inventory_delta=delta.to_proto(), num_deployed_units=_placed(c.ps, req.floor, r, c.now))
    if changed:
        res.updated_layout.CopyFrom(layout(c.st, player.id, req.floor))
    _save(session, c)
    return res


# =====================================================================================
# RPCs: leaderboards
# =====================================================================================


@rpc("get_expedition_leaderboard", pb.GetExpeditionLeaderboardRequest)
async def get_expedition_leaderboard(session: Session, req: pb.GetExpeditionLeaderboardRequest) -> pb.GetExpeditionLeaderboardResponse:
    """Club members by Club Expedition XP this season."""
    c = _ctx(session, require=False)
    res = pb.GetExpeditionLeaderboardResponse(leaderboard_expiry_time=_now() + LEADERBOARD_CACHE_S)
    if c is None:
        return res
    club = clubs.load_club(c.game, c.club_id)
    roles = {m.public_id: m.role for m in clubs.club_members(c.game, c.club_id)}
    rows = sorted(member_xp(c.game, c.club_id, c.st, c.now), key=lambda x: (-x[0], x[1]))
    for rank, (score, pid) in enumerate(rows, 1):
        e = res.leaderboard.add(current_score=score, rank=rank)
        e.player.CopyFrom(clubs.member_profile(c.game, pid, club, roles[pid]))
    return res


@rpc("get_expedition_boss_leaderboard", pb.GetExpeditionBossLeaderboardRequest)
async def get_expedition_boss_leaderboard(
    session: Session, req: pb.GetExpeditionBossLeaderboardRequest
) -> pb.GetExpeditionBossLeaderboardResponse:
    """Damage dealt to one boss by club members (the server-played ones' too)."""
    c = _ctx(session, require=False)
    res = pb.GetExpeditionBossLeaderboardResponse(leaderboard_expiry_time=_now() + LEADERBOARD_CACHE_S)
    if c is None:
        return res
    key = f"{req.floor}:{req.x}:{req.y}"
    club = clubs.load_club(c.game, c.club_id)
    rows = sorted(((int(ps.get("damage", {}).get(key, 0)), pid) for pid, ps in c.st["players"].items()), key=lambda x: (-x[0], x[1]))
    for rank, (dmg, pid) in enumerate([r for r in rows if r[0] > 0], 1):
        m = clubs.membership(c.game, pid)
        e = res.leaderboard.add(current_score=dmg, rank=rank)
        e.player.CopyFrom(clubs.member_profile(c.game, pid, club, m.role if m else 0))
    return res


# =====================================================================================
# Battles (ABattleService)
# =====================================================================================


def _squad(game: Game, player: pb.Player, req: pb.ClubExpeditionBattleStartRequest) -> tuple[list, list]:
    gd = game.gamedata
    if not req.units or len(req.units) > MAX_SQUAD or len(set(req.units)) != len(req.units):
        raise RpcError(pb.BAD_REQUEST, "invalid squad")
    if len(req.spells) > MAX_SPELLS:
        raise RpcError(pb.BAD_REQUEST, "too many spells")
    owned = {u.definition_id: u for u in player.unit_inventory}
    owned_spells = {s.definition_id: s for s in player.spell_inventory}
    if any(u not in owned for u in req.units) or any(s not in owned_spells for s in req.spells):
        raise RpcError(pb.BAD_REQUEST, "unit or spell not owned")
    return ([bb.player_unit(gd, owned[u]) for u in req.units],
            [bb.player_spell(gd, owned_spells[s], i) for i, s in enumerate(req.spells)])


def _spend_units(c: Ctx, units: list[int]) -> None:
    """Since 2021-12-18 a character once used is on cooldown until the next day, in battles as in beacon (deploy)
    rooms. Single-player only spends deployed units
    (config.Toggles.expedition_battle_unit_cooldown off)."""
    if not c.game.settings.toggles.expedition_battle_unit_cooldown:
        return
    _new_day(c.ps, c.now)
    if any(u in c.ps["units"] for u in units):
        raise RpcError(pb.BAD_REQUEST, "a unit was already used in the expedition today")
    c.ps["units"].extend(units)


def _save_squad(player: pb.Player, req: pb.ClubExpeditionBattleStartRequest) -> None:
    if not req.HasField("squad_save"):
        return
    gm, slot = req.squad_save.game_mode, req.squad_save.slot
    sel = next((s for s in player.squad_selections if s.game_mode == gm and s.slot == slot), None)
    if sel is None:
        sel = player.squad_selections.add(game_mode=gm, slot=slot)
    sel.unit_ids[:] = list(req.units)
    sel.spell_ids[:] = list(req.spells)
    sel.leader_unit_id = req.leader_unit


def bootstrap(game: Game, st: dict[str, Any], floor: int, r: Room, battle: int, units: list, spells: list,
              leader: int, player_level: int, battle_id: int) -> tuple[pb.BattleLib_Bootstrap, int]:
    """The battle setup (shaped as measured on the device); returns it and the boss's full health."""
    season, difficulty = int(st["season"]), int(st["difficulty"])
    level, rarity, gear = enemy_stats(difficulty, floor)
    template, enemy_ai = _battle_template()
    boss_hp = 0
    if r.type == BOSS:
        _, boss_id = boss_of(season, floor)
        ids = boss_minions(season, difficulty, floor, r.index)
        waves = [[bb.EnemySpec(content_id=i) for i in ids] + [bb.EnemySpec(content_id=boss_id, boss=True)]]
    else:
        waves = [[bb.EnemySpec(content_id=i, unique=w > 0) for i in ids] for w, ids in
                 enumerate(battle_waves(game.gamedata, season, difficulty, floor, r.index, battle))]
    bs = bb.pve_bootstrap(
        game.gamedata, battle_id=battle_id, ruleset=bb.RULESET["STANDARD_PVE"], enemy_ai=enemy_ai,
        enemies=[e for w in waves for e in w], waves=waves,
        enemy_level=level, enemy_rarity=rarity, enemy_gear_tier=gear, enemy_ability_level=0, squad=units,
        leader_definition_id=leader, spells=spells, player_level=player_level)
    bs.game_mode = GAME_MODE_EXPEDITION
    del bs.mutators[:]
    del bs.mutator_data_list[:]
    del bs.battle_values[:]
    bs.battle_values.extend(template.battle_values)
    encounters = list(bs.environment.map.encounters)
    bs.environment.CopyFrom(template.environment)
    del bs.environment.map.encounters[:]
    bs.environment.map.encounters.extend(encounters)
    for e in bs.environment.map.encounters:
        if e.cinematic:
            e.cinematic = "cin_boss_expedition_cut/boss_expedition_cut"
    del bs.environments[:]
    bs.environments.add().CopyFrom(bs.environment)
    if r.type == BOSS:
        for m in boss_mutators(st, floor):
            bs.mutators.append(m)
            bs.mutator_data_list.add(mutator=m)
        if (destined := destined_explorers(game, int(st["difficulty"]), floor)) is not None:
            bs.mutators.append(destined.mutator)
            bs.mutator_data_list.add(mutator=destined.mutator, unit_id_list=destined.units)
        pct = float(_room_state_ro(st, floor, r.index).get("health", 1.0))
        for p in bs.players:
            for sq in p.squads:
                for u in sq.units:
                    if not p.is_human and u.definition_id == boss_of(season, floor)[1]:
                        u.unit_type = bb.UNIT_TYPE["BOSS"]
                        u.health_percent = pct
                        boss_hp = int(u.health)
    return bs, boss_hp


def _start_ctx(session: Session, req: pb.ClubExpeditionBattleStartRequest) -> tuple[Ctx, int, Room, int]:
    """The caller's expedition with the battle `req` asks for checked (and its squad's units spent in it): the
    context, floor, room and battle index."""
    c = _ctx(session)
    assert c is not None
    _require_started(c)
    floor = int(req.floor_depth)
    r = _room(c, floor, req.room_x, req.room_y)
    if r.type not in (BATTLE, BOSS) or (r.type == BOSS) != req.is_boss:
        raise RpcError(pb.BAD_REQUEST, "no battle in this room")
    # a battle another member closed meanwhile: the code for which the client shows its "battle busy" alert
    if visibility(r, completed(c.st, floor)) != pb.UNLOCKED:
        raise RpcError(pb.CLUB_EXP_BATTLE_UNAVAILABLE_TO_JOIN_ERROR, "this room is not open")
    battle = 0 if r.type == BOSS else int(req.battle_index)
    if r.type == BATTLE and (battle >= r.battles or battle in _room_state_ro(c.st, floor, r.index).get("battles", [])):
        raise RpcError(pb.CLUB_EXP_BATTLE_UNAVAILABLE_TO_JOIN_ERROR, "this battle is already won")
    _spend_units(c, list(req.units))
    return c, floor, r, battle


@rpc("club_expedition_battle_start", pb.ClubExpeditionBattleStartRequest)
async def club_expedition_battle_start(
    session: Session, req: pb.ClubExpeditionBattleStartRequest
) -> pb.ClubExpeditionBattleStartResponse:
    c, floor, r, battle = _start_ctx(session, req)
    player = session.player
    units, spells = _squad(c.game, player, req)
    owned = {u.definition_id: u for u in player.unit_inventory}
    if problem := battle_restrictions.restriction_problem(
            c.game.gamedata, room_rule(c.game.gamedata, int(c.st["difficulty"]), r), [owned[u] for u in req.units]):
        raise RpcError(pb.BAD_REQUEST, f"battle room: {problem}")
    battle_id = _rng("battle", c.club_id, c.st["season"], floor, r.index, battle, c.now, player.id).getrandbits(52)
    bs, boss_hp = bootstrap(c.game, c.st, floor, r, battle, units, spells, req.leader_unit, int(player.level), battle_id)
    remote_id = await remote_pve.begin(session, "club_expedition_battle_start", bs)  # before the energy is spent
    if remote_id:  # the club's expedition may have changed while the battle server took the battle: start again from
        c, floor, r, battle = _start_ctx(session, req)  # the stored state (written below), checked once more
    item = energy_item(c.game)
    energy.spend(c.game.gamedata, player, item, ENERGY_COST, c.now)
    enemies = sum(len(sq.units) for p in bs.players if not p.is_human for sq in p.squads)
    c.ps["battle"] = {"floor": floor, "index": r.index, "battle": battle, "boss_hp": boss_hp, "enemies": enemies,
                      "remote": remote_id}  # run on the battle server (remote_pve): its report decides the result
    _save_squad(player, req)
    from arcane_server.handlers.inbox_store import record_daily

    # optional daily quest (expedition battles): counted when the battle starts (club_expedition_battle_start
    # pushes it at 1/1, measured on the device)
    record_daily(session, "expedition_battle")
    _save(session, c)
    res = pb.ClubExpeditionBattleStartResponse(bootstrap_bytes=bb.bootstrap_bytes(bs), player_id=1)
    if r.type == BOSS:
        res.active_auras.extend(boss_auras(c.game, c.st, floor))
        res.inactive_auras.extend(spent_beacon_auras(c.game, c.st, floor))
    res.inventory_delta.items.add(id=item, count=-ENERGY_COST)
    return res


def _boss_damage(game: Game, req: pb.ClubExpeditionBattleEndRequest) -> int:
    tracker = int(_const(game, "expeditionDamageBattleActivityTrackerId", DEFAULT_DAMAGE_TRACKER))
    return sum(int(a.activity_value) for a in req.activity_results if a.tracker_def_id == tracker)


@rpc("club_expedition_battle_end", pb.ClubExpeditionBattleEndRequest)
async def club_expedition_battle_end(session: Session, req: pb.ClubExpeditionBattleEndRequest) -> pb.ClubExpeditionBattleEndResponse:
    c = _ctx(session)
    assert c is not None
    player = session.player
    b = c.ps.get("battle")
    if b is None:
        raise RpcError(pb.NOT_FOUND, "no expedition battle in progress")
    # a remote battle: the battle server's report (the win, the boss damage) decides, not what the client claims (not
    # reported yet: the battle stays as stored, nothing was saved)
    remote_pve.settle(session, b.get("remote", ""), req, lambda: None)
    del c.ps["battle"]
    floor, index, battle = int(b["floor"]), int(b["index"]), int(b["battle"])
    r = floor_board(c.st, floor).rooms[index]
    rs = room_state(c.st, floor, index)
    res = pb.ClubExpeditionBattleEndResponse()
    delta = Delta()
    if r.type == BOSS:
        hp = max(1, int(b.get("boss_hp") or 1))
        pct = float(rs.get("health", 1.0))
        left = hp * pct
        dealt = left if req.win else min(left, float(_boss_damage(c.game, req)))
        pct = 0.0 if req.win else max(0.0, (left - dealt) / hp)
        rs["health"] = pct
        key = f"{floor}:{r.x}:{r.y}"
        c.ps["damage"][key] = int(c.ps["damage"].get(key, 0)) + round(dealt)
        res.new_health_percent = pct
        if dealt > 0:
            _add_xp(c, player, BATTLE_XP, delta)
        if pct <= 0.0 and not rs.get("done"):
            rs["done"] = True
            res.room_completed = True
            _add_xp(c, player, BOSS_KILL_XP, delta)
            p = _add_pending(c.ps, "floor", floor, index,
                             floor_rewards(int(c.st["difficulty"]), floor) + festivals.chest_coins(c.now, boss=True))
            res.reward.CopyFrom(pending_reward(c.st, p))
            if floor == int(c.st["highest"]) and floor + 1 < NUM_FLOORS:
                c.st["highest"] = floor + 1
                res.new_status.CopyFrom(status(c.game, c.st, player.id, c.now, c.club_id))
    elif not req.win or req.quit:
        _add_xp(c, player, LOSS_XP, delta)  # "Receive 25 points" for a lost / forfeited battle room battle
    else:
        won = rs.setdefault("battles", [])
        if battle not in won:
            won.append(battle)
            rs.setdefault("by", {})[str(battle)] = player.id
        _add_xp(c, player, BATTLE_XP, delta)
        if len(won) >= r.battles and not rs.get("done"):
            rs["done"] = True
            res.room_completed = True
    if req.win and not req.quit:
        from arcane_server.handlers import club_quests  # imports clubs, which imports this module

        club_quests.record(session, "defeat", int(b.get("enemies", 0)))
    res.inventory_delta.CopyFrom(delta.to_proto())
    _save(session, c)
    return res


# =====================================================================================
# Club milestones (events.py routes get_event_milestone_rewards / claim_event_milestone_reward /
# get_event_milestone_contributions of an expedition table here; the client's milestone screen)
# =====================================================================================


def owns_table(game: Game, table_id: int, now: int) -> bool:
    season = season_of(game, now)[0]
    return table_id in (milestone_table_id(season), milestone_table_id(season - 1))


def _club_members(game: Game, club_id: str, st: dict[str, Any], now: int) -> list[pb.EventMilestoneRewardClubMemberEntry]:
    club = clubs.load_club(game, club_id)
    roles = {m.public_id: m.role for m in clubs.club_members(game, club_id)}
    rows = [pb.EventMilestoneRewardClubMemberEntry(player=clubs.member_profile(game, pid, club, roles[pid]),
                                                   amount_earned=xp)
            for xp, pid in member_xp(game, club_id, st, now)]
    rows.sort(key=lambda r: (-r.amount_earned, r.player.username))
    return rows


def milestone_rewards(session: Session, table_id: int) -> pb.GetEventMilestoneRewardsResponse:
    c = _ctx(session)
    assert c is not None
    t = milestone_table(c.game, c.now, c.st, c.ps)
    _save(session, c)
    return pb.GetEventMilestoneRewardsResponse(reward_table=t, club_members=_club_members(c.game, c.club_id, c.st, c.now),
                                               stamped_public_club_id=c.club_id)


def contributions(session: Session) -> pb.GetEventMilestoneContributionsResponse:
    c = _ctx(session)
    assert c is not None
    return pb.GetEventMilestoneContributionsResponse(club_members=_club_members(c.game, c.club_id, c.st, c.now))


def claim(session: Session, table_id: int, reward_id: int) -> pb.ClaimEventMilestoneRewardResponse:
    c = _ctx(session)
    assert c is not None
    if table_id != milestone_table_id(int(c.st["season"])):
        raise RpcError(pb.BAD_REQUEST, "that expedition has ended")
    table = club_milestones(c.game, c.st)
    if not 0 <= reward_id < len(table):
        raise RpcError(pb.NOT_FOUND, f"expedition milestone {reward_id}")
    if reward_id in c.ps["milestones"]:
        raise RpcError(pb.BAD_REQUEST, f"expedition milestone {reward_id} already claimed")
    need, items, _ = table[reward_id]
    have = club_xp(c.game, c.club_id, c.st, c.now)
    if have < need:
        raise RpcError(pb.BAD_REQUEST, f"expedition milestone {reward_id} needs {need} club XP, the club has {have}")
    delta = Delta()
    grant_rewards(c.game.gamedata, session.player, items, delta, c.now)
    c.ps["milestones"] = sorted(set(c.ps["milestones"]) | {reward_id})
    _save(session, c)
    return pb.ClaimEventMilestoneRewardResponse(inventory_delta=delta.to_proto())


def resolve_expired(session: Session, now: int) -> list[tuple[int, pb.InventoryDelta, str]]:
    """EXPEDITION_INFO: the expedition ends with the week and unclaimed rewards are granted; the club
    milestones of the last season the player reached and did not claim are granted once it is over (in the player's
    current club; once). Returns (table id, delta, analytics tag) for events.resolve_expired_milestones."""
    game, player = session.game, session.player
    m = clubs.membership(game, player.id)
    if m is None:
        return []
    season = season_of(game, now)[0] - 1
    st = load(game, m.club_id, season)
    if not st["started"]:
        return []
    ps = player_state(st, player.id)
    if ps.get("resolved"):
        return []
    ps["resolved"] = True
    _, _, end = season_of(game, now - season_length(game))
    advance(game, m.club_id, st, end)
    have = club_xp(game, m.club_id, st, end)
    due = [i for i, (need, _, _) in enumerate(club_milestones(game, st))
           if i not in ps["milestones"] and need <= have]
    out = []
    if due:
        delta = Delta()
        table = club_milestones(game, st)
        for i in due:
            grant_rewards(game.gamedata, player, table[i][1], delta, now)
        ps["milestones"] = sorted(set(ps["milestones"]) | set(due))
        out.append((milestone_table_id(season), delta.to_proto(), "expedition"))
        session.save()
    store(game, m.club_id, st)
    return out
