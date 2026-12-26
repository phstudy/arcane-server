"""item_sources: the one list of every way the server grants an item, and what it proves: every obtainable character
can be unlocked within two years of the schedule."""

from __future__ import annotations

from collections import defaultdict

from arcane_server import item_sources, loc_text
from arcane_server.app import GAME
from arcane_server.game import playable_units

from conftest import TEST_NOW

START = int(TEST_NOW.timestamp())
TWO_YEARS = 730 * 86400
EMPTY_IN_THIS_CONTENT: set[str] = set()  # every source grants something in this content
NO_FIND_ROW = ("contests", "login_calendars", "stamps", "streak", "showdown", "mail", "flash_gifts", "friends")


_TWO_YEARS: list[tuple[item_sources.Grant, ...]] = []


def _two_years(game) -> tuple[item_sources.Grant, ...]:
    """Every grant of two years from the tests' start (computed once: the same content and settings in every test)."""
    if not _TWO_YEARS:
        _TWO_YEARS.append(tuple(item_sources.grants(game, START, START + TWO_YEARS)))
    return _TWO_YEARS[0]


def test_every_reward_system_is_registered(server):
    assert item_sources.problems(server.server.app[GAME]) == []


def test_an_unregistered_handlers_module_is_named(server, monkeypatch):
    monkeypatch.delitem(item_sources.MODULES, "festivals")
    assert any("handlers/festivals.py" in p and "item_sources.MODULES" in p
               for p in item_sources.problems(server.server.app[GAME]))
    monkeypatch.delitem(item_sources.FOR_KIND, "stamp_card")
    assert any("'stamp_card'" in p for p in item_sources.problems(server.server.app[GAME]))


def test_every_obtainable_character_can_be_unlocked_within_two_years(server):
    """Each character the player can own (unit.obtainable, not hidden, STANDARD) gets its unlock's tokens (or itself)
    from a source that gives them again and again, or from the guaranteed takes of the scheduled ones."""
    game = server.server.app[GAME]
    by_item = defaultdict(list)
    for g in _two_years(game):
        by_item[g.item].append(g)
    names = loc_text.english(game)
    missing = []
    for u in playable_units(game.gamedata):
        r = item_sources.reach(game, u, by_item[int(u["promotionMaterial"])] + by_item[int(u["id"])])
        if not r.ok:
            missing.append(f"{names.get(u.get('nameKey', ''), u['id'])} ({u['id']}): needs {r.need} tokens, "
                           f"guaranteed {r.guaranteed}")
    assert not missing, "characters that cannot be unlocked: give each a source the original had, or list it in " \
                        "docs/DIFFERENCES.md:\n" + "\n".join(missing)


# Characters whose guaranteed free grants over two years fall short of 330 (7 stars) in item_sources.grants():
# - Jafar, Platinum Elsa: one-time lifetime events cap below 330 and have no repeatable free source.
# - 9 contest-rank characters: bottom-band (#51+) contest payouts over 2 years are <330 (higher ranks or >2 years reach 330).
SEVEN_STAR_EXCEPTIONS: dict[str, str] = {
    "JAFAR": "lifetime event gives 230 once + 5 free passport = 235 (short 95; Jafar Raid drops Genie Jafar)",
    "PLATINUM ELSA": "lifetime event gives 250 once + 20 Arena lowest league = 270 (short 60; top Arena league reaches 450)",
    "MILO THATCH": "contest-rank dependent (157 at #51+ in 2y; #11-25 reaches 330)",
    "PEPA MADRIGAL": "contest-rank dependent (165 at #51+ in 2y; #26-50 reaches 330)",
    "BRUNO MADRIGAL": "contest-rank dependent (170 at #51+ in 2y; #26-50 reaches 330)",
    "LINGUINI AND REMY": "contest-rank dependent (170 at #51+ in 2y; #26-50 reaches 330)",
    "TIANA": "contest-rank dependent (173 at #51+ in 2y; #26-50 reaches 330)",
    "FRANK WOLFF": "contest-rank dependent (175 at #51+ in 2y; #26-50 reaches 330)",
    "LILY HOUGHTON": "contest-rank dependent (175 at #51+ in 2y; #26-50 reaches 330)",
    "PLATINUM MINNIE": "contest-rank dependent (190 at #51+ in 2y; #11-25 reaches 330)",
    "ELIZABETH SWANN": "contest-rank dependent (276 at #51+ in 2y; #26-50 reaches 330)",
}

# Gear a playable character needs that no regular source gives and no recipe makes: only the club's donations.
GEAR_SOURCE_EXCEPTIONS = {
    "ENCHANTMENT_01_DEFENSE_HEALTH_NAME": "Platinum Donald's; no source of the original is known",
    "ENCHANTMENT_02_HEALTH_RECOVERY_NAME": "Platinum Donald's; no source of the original is known",
}


def test_every_gear_a_character_needs_can_be_earned_or_crafted(server):
    """Player report 2026-12-24: Bruno's and Pepa's T1 Hex Mote came only from club requests and a rare paid offer.
    Every gear item in a playable character's slots has a regular source, or a recipe whose parts do."""
    import re

    game = server.server.app[GAME]
    items = game.gamedata.by_id("inventoryItem")
    regular = {g.item for g in _two_years(game) if g.system not in ("club_requests", "special_offers")}

    def obtainable(item: int, above: tuple[int, ...] = ()) -> bool:
        if item in regular:
            return True
        parts = [int(p["itemId"]) for p in ((items.get(item) or {}).get("recipe") or {}).get("ingredients") or ()]
        return bool(parts) and item not in above and all(obtainable(p, (*above, item)) for p in parts)

    gear = {i: r["nameKey"] for i, r in items.items()
            if r.get("type") == "UNIT_GEAR" and r.get("nameKey", "").startswith("ENCHANTMENT_")}
    needed = {int(n) for u in playable_units(game.gamedata) for n in re.findall(r"\d+", str(u))} & set(gear)
    assert len(needed) > 100
    assert {gear[i] for i in needed if not obtainable(i)} == set(GEAR_SOURCE_EXCEPTIONS)


FREE_REPEATABLE_SYSTEMS = frozenset({"campaign", "shipments", "daily_quests", "raids", "events", "tower_events"})


def _free_7star_ok(grants: list[item_sources.Grant], need: int) -> tuple[bool, int]:
    total = 0
    for g in grants:
        if "purchase" in g.gate or "pass" in g.gate or g.gate == "stamps":
            continue
        if g.takes == 0:
            if g.system in FREE_REPEATABLE_SYSTEMS or (g.system == "store" and g.least > 0):
                return True, total
            continue
        if g.least > 0:
            total += g.least * g.takes
    return total >= need, total


def test_every_obtainable_character_can_reach_7_stars_within_two_years(server):
    """Every obtainable character reaches 7 stars (330 tokens) from free repeatable or guaranteed grants within two
    years, except those explicitly listed in SEVEN_STAR_EXCEPTIONS with a reason."""
    game = server.server.app[GAME]
    c = game.gamedata.single("constants")
    table = game.gamedata.by_id("unitPromotionTable").get(int(c.get("unitPromotionTableRef", 0))) or c.get("unitPromotionTable") or {}
    need_7 = sum(int(r["promotionMaterialCount"]) for r in table["rarityLevelRecipe"][1:8])
    by_item = defaultdict(list)
    for g in _two_years(game):
        by_item[g.item].append(g)
    names = loc_text.english(game)
    short: dict[str, int] = {}
    for u in playable_units(game.gamedata):
        name = names.get(u.get("nameKey", ""), str(u["id"]))
        ok, total = _free_7star_ok(by_item[int(u["promotionMaterial"])], need_7)
        if not ok:
            short[name] = total
    unexpected = {k: v for k, v in short.items() if k not in SEVEN_STAR_EXCEPTIONS}
    stale = set(SEVEN_STAR_EXCEPTIONS) - set(short)
    assert not unexpected, "characters that cannot reach 7 stars free in 2y:\n" + "\n".join(
        f"  {k}: {v}/{need_7}" for k, v in sorted(unexpected.items()))
    assert not stale, f"SEVEN_STAR_EXCEPTIONS entries that now reach 7 stars: {sorted(stale)}"


# Obtainable UNIT_SKIN items attached to playable units that have no grant in two years (empty: all 44 are covered;
# 3 other UNIT_SKIN inventoryItem rows have empty nameKey and belong to no unit).
SKIN_SOURCE_EXCEPTIONS: dict[int, str] = {}


def test_every_obtainable_unit_skin_has_a_source_within_two_years(server):
    """Every UNIT_SKIN attached to an obtainable character has at least one grant within two years."""
    game = server.server.app[GAME]
    by_item = defaultdict(list)
    for g in _two_years(game):
        by_item[g.item].append(g)
    items = game.gamedata.by_id("inventoryItem")
    names = loc_text.english(game)
    missing: dict[int, str] = {}
    for u in playable_units(game.gamedata):
        for sk in u.get("skins") or ():
            sid = int(sk.get("skinItemId", 0))
            if not sid or sid not in items:
                continue
            if not by_item.get(sid):
                nk = items[sid].get("nameKey", "")
                missing[sid] = names.get(nk, nk or str(sid))
    unexpected = {k: v for k, v in missing.items() if k not in SKIN_SOURCE_EXCEPTIONS}
    stale = set(SKIN_SOURCE_EXCEPTIONS) - set(missing)
    assert not unexpected, "obtainable skins with no source in 2y:\n" + "\n".join(
        f"  {k}: {v}" for k, v in sorted(unexpected.items()))
    assert not stale, f"SKIN_SOURCE_EXCEPTIONS entries that now have sources: {sorted(stale)}"


NOT_PLAYER_OWNED_KEYS = frozenset({
    "",
    "DEPRECATED",
    "UNIT_PROMO_MAT_PLACEHOLDER",
    "ITEM_UNKNOWNITEM_NAME",
    "DEMO_SEASON_XP_NAME",
})


def test_every_player_owned_inventory_item_has_a_source_within_two_years(server):
    """Every player-owned gamedata inventoryItem (non-empty English nameKey, not deprecated/placeholder) has a grant
    in item_sources over two years (or is craftable from granted items), or is listed in SOURCELESS_ITEMS with a
    category and reason."""
    from sourceless_items import SOURCELESS_ITEMS

    from arcane_server.gamedata import REWARD_ITEM_REPLACEMENTS

    game = server.server.app[GAME]
    granted = {g.item for g in _two_years(game)}
    items = {int(i["id"]): i for i in game.gamedata.table("inventoryItem")}
    names = loc_text.english(game)

    obtainable = set(granted)
    changed = True
    while changed:
        changed = False
        for iid, i in items.items():
            if iid in obtainable:
                continue
            ing = (i.get("recipe") or {}).get("ingredients") or []
            if ing and all(int(x["itemId"]) in obtainable for x in ing):
                obtainable.add(iid)
                changed = True

    missing: dict[int, str] = {}
    for iid, i in items.items():
        if iid in obtainable or iid in REWARD_ITEM_REPLACEMENTS:  # paid as its replacement, never itself
            continue
        nk = i.get("nameKey", "")
        en = names.get(nk, "")
        if nk in NOT_PLAYER_OWNED_KEYS or not en:
            continue
        missing[iid] = f"{i.get('type')} {en} ({nk})"

    unexpected = {k: v for k, v in missing.items() if k not in SOURCELESS_ITEMS}
    stale = set(SOURCELESS_ITEMS) - set(missing)
    assert not unexpected, (
        "inventory items with no source in 2y — add the original's source to item_sources, or add the item to "
        "tests/sourceless_items.py (SOURCELESS_ITEMS) with a category and reason:\n"
        + "\n".join(f"  {k}: {v}" for k, v in sorted(unexpected.items()))
    )
    assert not stale, (
        "SOURCELESS_ITEMS entries that now have a grant (remove stale exceptions from tests/sourceless_items.py):\n"
        + "\n".join(f"  {k}: {SOURCELESS_ITEMS[k]}" for k in sorted(stale))
    )


BATTLE_LOOT = ("campaign", "daily_events", "events", "tower_events", "towers")  # rolled by campaign.roll_loot


def test_every_gear_item_dropped_by_chance_has_its_gear_tier(server):
    """Every gear item (gear pieces and their binders, distillates, reagents) that a battle drops by chance (the
    systems whose loot campaign.roll_loot rolls) resolves to a gear tier (campaign.gear_tier), so it drops at its
    tier's rate (campaign.drop_chance), never at the default by accident."""
    from arcane_server.handlers import campaign

    game = server.server.app[GAME]
    items = game.gamedata.by_id("inventoryItem")
    chance = [g for g in _two_years(game) if g.system in BATTLE_LOOT and g.least == 0
              and items.get(g.item, {}).get("type") == "UNIT_GEAR"]
    assert {g.system for g in chance} == {"campaign", "daily_events", "events"} and len({g.item for g in chance}) > 100
    assert sorted({(g.item, g.system) for g in chance if campaign.gear_tier(game.gamedata, g.item) is None}) == []


def test_every_source_grants_real_items_with_find_rows(server):
    game = server.server.app[GAME]
    known = set(game.gamedata.by_id("inventoryItem")) | set(game.gamedata.by_id("unit"))
    by_system = defaultdict(list)
    for g in _two_years(game):
        by_system[g.system].append(g)
    assert set(by_system) == set(item_sources.SOURCES) - EMPTY_IN_THIS_CONTENT
    for system, found in by_system.items():
        assert {g.item for g in found} <= known, system
        assert all(0 <= g.least <= g.most and g.begin < g.end and g.takes >= 0 for g in found), system
        assert all(r.field in item_sources.FIND_FIELDS for g in found for r in g.rows), system
    for system in NO_FIND_ROW:  # the client's FIND has no row for these
        assert not any(g.rows for g in by_system[system]), system


def test_a_day_is_part_of_two_years(server):
    """A source answers for the range asked: what a day from the start lists, two years from it list too."""
    game = server.server.app[GAME]
    day = item_sources.grants(game, START, START + 86400)
    assert day and all(g.end > START and g.begin < START + 86400 for g in day)
    longer = {(g.system, g.item, g.begin) for g in _two_years(game)}
    assert {(g.system, g.item, g.begin) for g in day} - longer == set()
