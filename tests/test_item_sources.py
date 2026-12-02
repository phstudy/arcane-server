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
EMPTY_IN_THIS_CONTENT = {"pvp_pack"}  # content/live/pvp_takeovers.json lists no takeover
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
