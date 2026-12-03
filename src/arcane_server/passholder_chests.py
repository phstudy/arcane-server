"""The Passholder tab's Passholder Chests: T4-T9 gear for Passholder Coins, one chest per gear tier, by player level.

What the client and other sources state:
- the chests and their texts: localization STORE_ITEM_PASSHOLDER_CHEST_NAME / _T4_DESC .. _T9_DESC, the art bundle
  store_chest_2x_passholder, CURRENCY_PASSHOLDER_DESC (more chests become available as the player level rises);
- T4-T8 unlock levels 10 / 35 / 50 / 60 / 70: the game's announcement (2021-06), "some with chances for full gear
  pieces";
- the price, 1,000 coins each for T4-T8: a published price list (2021-06), marked tentative there.
Estimated (rules from the game's own data, checked by `problems`):
- T9 opens at level 80: T5-T8's announced levels are their tier's lowest gear slot unit level rounded down to a
  multiple of 5 (36 -> 35, 51 -> 50, 60, 70); T9's is 80. T9 costs 1,000 like the others;
- contents, from gamedata: tier n's full pieces are the gear of the obtainable characters' tier-n slots
  (unit.gearTiers), its materials the gear in those pieces' recipes that is no slot's piece (distillates, binders,
  reagents, curios, artifacts, ...). An opening is one material card (each material equally likely, as many as one
  recipe of the tier uses, the equal odds of the Onward Chest's gear card) plus a full piece (each equally likely)
  with PIECE_CHANCE. The same price list valued the T5-T7 chests at 1,085 / 2,220 / 1,413 gems, where one
  material card of those tiers is worth 795 / 1,882 / 1,407 (gamedata gem prices): the rest, over the tier's mean
  piece price, is a piece chance of 6.5% / 1.1% / 0.0%; PIECE_CHANCE is their median, 1%.
Below its level a chest is not offered (as the VIP cards before level 12): the client shows one lock message per
store tab (the tab's unlock_requirement_key), and the tab holds other items.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

from arcane_server import loot
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.gamedata import Gamedata

COIN = 7707209185139104  # CURRENCY_PASSHOLDER
TAB = 2693814162969865  # the Passholder tab (the coin's deep link: STORE_TAB, this sublocation)
PRICE = 1000
PIECE_CHANCE = 0.01
NAME_KEY = "STORE_ITEM_PASSHOLDER_CHEST_NAME"
IMAGE = "store_chest_2x_passholder/chest_2x_passholder"
LEVEL_STEP = 5  # unlock level = the tier's lowest gear slot unit level, rounded down to this (T5-T8 announced)
NO_LIMIT_TS = 18446744011573954816


@dataclass(frozen=True)
class Chest:
    id: int
    tier: int
    level: int  # player level it opens at
    announced: bool  # level and price from the announcement / price list (False: estimated, T9)


CHESTS: tuple[Chest, ...] = (
    Chest(2563067267143406, 4, 10, True),
    Chest(6117618387432073, 5, 35, True),
    Chest(4488911526363922, 6, 50, True),
    Chest(6653236952755800, 7, 60, True),
    Chest(8053902579111589, 8, 70, True),
    Chest(2127931037177998, 9, 80, False),
)
BY_ID = {c.id: c for c in CHESTS}


def chest_id(tier: int) -> int:
    return next(c.id for c in CHESTS if c.tier == tier)


def is_chest(store_item_id: int) -> bool:
    return store_item_id in BY_ID


def offered(store_item_id: int, player_level: int) -> bool:
    return player_level >= BY_ID[store_item_id].level


def store_items() -> tuple[pb.StoreItem, ...]:
    """The chests as store items, shaped like the captured currency chest (the Toy Story Chest): no purchase limit.
    Their contents are added per player (`item_counts`, needs gamedata)."""
    out = []
    for c in CHESTS:
        it = pb.StoreItem(id=c.id, name_key=NAME_KEY, subtitle_key=f"STORE_ITEM_PASSHOLDER_CHEST_T{c.tier}_DESC",
                          main_image=IMAGE, box_back_asset=IMAGE)
        it.cost.CopyFrom(pb.ItemCount(item_id=COIN, count=PRICE))
        it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
        it.frame_color.CopyFrom(pb.Color(r=112, g=95, b=152, a=1.0))
        out.append(it)
    return tuple(out)


@dataclass(frozen=True)
class Gear:
    pieces: tuple[int, ...]
    materials: tuple[tuple[int, int], ...]  # (item, count one recipe uses)
    lowest_slot_level: int


@cache
def _slots(gd: Gamedata) -> dict[int, list[dict]]:
    """Gear tier -> the gear slots of every obtainable character at that tier."""
    out: dict[int, list[dict]] = {}
    for u in gd.table("unit"):
        if u.get("obtainable"):
            for t, tier in enumerate(u.get("gearTiers") or [], 1):
                out.setdefault(t, []).extend(tier.get("slot") or [])
    return out


@cache
def gear(gd: Gamedata, tier: int) -> Gear:
    slots = _slots(gd)
    every = {s["gearItem"] for ss in slots.values() for s in ss}
    pieces = sorted({s["gearItem"] for s in slots.get(tier, [])})
    items = gd.by_id("inventoryItem")
    counts: dict[int, int] = {}
    for p in pieces:
        for g in (items[p].get("recipe") or {}).get("ingredients") or []:
            i = int(g["itemId"])
            if i not in every and items.get(i, {}).get("type") == "UNIT_GEAR":
                counts[i] = max(counts.get(i, 0), int(g["count"]))
    return Gear(tuple(pieces), tuple(sorted(counts.items())),
                min((int(s.get("requiredUnitLevel", 0)) for s in slots.get(tier, [])), default=0))


@cache
def table(gd: Gamedata, tier: int) -> loot.Table:
    g = gear(gd, tier)
    return [loot.Slot(tuple(loot.Option(i, n, n, 1 / len(g.materials)) for i, n in g.materials)),
            loot.Slot(tuple(loot.Option(i, 1, 1, 1 / len(g.pieces)) for i in g.pieces), PIECE_CHANCE)]


def item_counts(gd: Gamedata, tier: int) -> list[pb.ItemCountRange]:
    """What a chest lists as its contents: every material and piece it can drop (none guaranteed)."""
    g = gear(gd, tier)
    rows = [*g.materials, *((p, 1) for p in g.pieces)]
    return [pb.ItemCountRange(item_id=i, count_min=n, count_max=n) for i, n in sorted(rows)]


def problems(gd: Gamedata) -> list[str]:
    """Startup check: every chest's tier has pieces and materials, and its unlock level follows the levels' rule
    (the tier's lowest gear slot unit level rounded down to LEVEL_STEP) for every tier but T4 (announced at 10)."""
    out = []
    for c in CHESTS:
        g = gear(gd, c.tier)
        where = f"Passholder Chest T{c.tier}"
        if not g.pieces or not g.materials:
            out.append(f"{where}: gamedata has no tier {c.tier} gear pieces or materials")
        if c.tier > 4 and c.level != g.lowest_slot_level // LEVEL_STEP * LEVEL_STEP:
            out.append(f"{where}: opens at {c.level}, the level rule gives "
                       f"{g.lowest_slot_level // LEVEL_STEP * LEVEL_STEP}")
    return out
