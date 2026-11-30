"""Gem value of what a store pack grants: the price of the packs that raise whole squads at once (Mystic Leap,
Sorcery Surge), sold for the value of their contents (a real-money price x 100 let one free weekly gem pack buy
several).

One rule, from the game's own gem prices:
- a character raised to N stars counts the character tokens it takes from zero to N stars (unitPromotionTable, at
  least its unlock stars) at the token's gem price; levels, gear tiers and ability levels are not counted (their
  only gem prices are the gear merchant's, far above anything else);
- every granted item counts its gem value per unit: gems 1, gamedata gem prices and conversions and the store's
  single-currency packs (inbox_store._valuation), else the cheapest exchange slot selling it for an item of known
  value (content/store/shipments.json, e.g. 100 Ultimate Chest tickets for 3100 gems);
- the sum, rounded up to a whole hundred.
An item with no gem price anywhere must be listed in NO_GEM_PRICE (startup check, `problems`)."""

from __future__ import annotations

import math
from collections.abc import Iterable
from functools import cache

from arcane_server.gamedata import Gamedata

GEMS = 31
ROUND_TO = 100
# inventoryItem.costs placeholder of an item the gem merchant never sold (SPELL_MAT_HUNNY_POT_NAME): not a price
NOT_FOR_SALE_GEMS = 999_999_999
# Granted items the game sells nowhere for gems (no gamedata price or conversion, no store pack, no exchange slot):
# counted as 0. Passholder coins, the offense / speed sorcerer's stones, the Hunny Pot spell material.
NO_GEM_PRICE = frozenset({7707209185139104, 5937770926925881, 7441933598335231, 473667553641516})


def _known(v: float | None) -> float | None:
    return v if v is not None and v < NOT_FOR_SALE_GEMS else None


@cache
def _exchange_prices(gd: Gamedata) -> dict[int, float]:
    """Gems per unit of each item an exchange slot sells for an item of known value (the cheapest slot)."""
    from arcane_server.handlers import inbox_store as st

    val = st._valuation(gd)
    out: dict[int, float] = {}
    for sh in st.original_shipments():
        for slot in sh.items:
            pay = _known(val.unit(slot.cost.item_id))
            if pay is None or slot.item.count <= 0:
                continue
            per = pay * slot.cost.count / slot.item.count
            out[slot.item.item_id] = min(out.get(slot.item.item_id, math.inf), per)
    return out


def unit_gems(gd: Gamedata, item_id: int) -> float | None:
    """Gem value of one unit of an item (None: the game sells it nowhere for gems)."""
    from arcane_server.handlers import inbox_store as st

    v = _known(st._valuation(gd).unit(item_id))
    return v if v is not None else _exchange_prices(gd).get(item_id)


def _promotion_tokens(gd: Gamedata, unit_id: int, rarity: int) -> tuple[int, int]:
    """(token item, tokens from zero to `rarity` stars, at least the unit's unlock stars)."""
    from arcane_server.unit_stats import rules_for

    rules = rules_for(gd)
    udef = rules.unit_def(unit_id) or {}
    recipes = rules.promotion_table["rarityLevelRecipe"]
    stars = min(max(rarity, int(udef.get("unlockRarity", 1))), len(recipes) - 1)
    return int(udef.get("promotionMaterial", 0)), sum(int(r["promotionMaterialCount"]) for r in recipes[1:stars + 1])


@cache
def pack_gems(gd: Gamedata, units: tuple[int, ...], rarity: int, grants: tuple[tuple[int, int], ...]) -> int:
    """The price of a pack that raises `units` to `rarity` stars and grants `grants` (see module doc)."""
    total = 0.0
    for uid in units:
        token, n = _promotion_tokens(gd, uid, rarity)
        total += n * (unit_gems(gd, token) or 0.0)
    for item_id, count in grants:
        total += count * (unit_gems(gd, item_id) or 0.0)
    return math.ceil(total / ROUND_TO) * ROUND_TO


def problems(gd: Gamedata, where: str, units: Iterable[int], grants: Iterable[tuple[int, int]]) -> list[str]:
    """A raised character whose tokens have no gem price, or a granted item without one that NO_GEM_PRICE does not
    list: the pack's price would leave it out unnoticed."""
    out = []
    for uid in units:
        token, _ = _promotion_tokens(gd, uid, 1)
        if unit_gems(gd, token) is None:
            out.append(f"{where}: the tokens of unit {uid} ({token}) have no gem price")
    for item_id, _ in grants:
        if unit_gems(gd, item_id) is None and item_id not in NO_GEM_PRICE:
            out.append(f"{where}: item {item_id} has no gem price; give it one or list it in pack_value.NO_GEM_PRICE")
    return out
