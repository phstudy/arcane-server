"""Event-coin chests (content/store/event_store.json): every rotating story event that awards an event currency
has a spendable chest in the store while it runs, and passes content_problems and required_parts."""

from __future__ import annotations

import pytest

from conftest import rotation_times

from arcane_server import required_parts
from arcane_server.handlers import events as ev, inbox_store
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.requires_client_data

ROTATION_START = 1704067200  # 2024-01-01 00:00 UTC (fixed game-time anchor, independent of wall clock)

NEW_CHESTS = [
    pytest.param(2021060900000001, "CR_CHEST_NAME", 8392488448223413, 10000, 5146153709895701, id="seeing_spots"),
    pytest.param(2020022000000001, "STORE_ITEM_LK_CHEST_NAME", 6880267225955015, 10000, 2745372405287393, id="lion_king"),
    pytest.param(7245410380316363, "STORE_ITEM_TECH_CHEST_NAME", 4981819270825109, 10000, 5721890487063550, id="gizmoduck"),
    pytest.param(2021042000000001, "STORE_ITEM_KUMANDRA_CHEST_NAME", 391536129644826, 10000, 6060808516526379, id="raya"),
    pytest.param(2022062400000001, "STORE_ITEM_INTERSTELLAR_CHEST_NAME", 3554422005905673, 10000, 3446373642930245, id="to_infinity"),
    pytest.param(2023083100000001, "STORE_ITEM_PIRATES_CHEST_NAME", 5104125034186356, 10, 3015125856388451, id="pirates"),
    pytest.param(168157305491934, "STORE_INC_CHEST_NAME", 1667207707483612, 10000, 4911089388896772, id="incredibles"),
    pytest.param(2918346833003376, "STORE_ITEM_VT_2X_GACHA_NAME", 6409005439950003, 10000, 6630231426722794, id="villaintines"),
]


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.app[GAME]


def _event_time(cat: ev.Catalog, group_id: int) -> int:
    for t in rotation_times(cat, ROTATION_START):
        if any(w.group_id == group_id for w in cat.windows(t)):
            return t
    raise AssertionError(f"event group {group_id} never ran in rotation")


def test_event_store_content_has_no_problems(game):
    assert inbox_store.content_problems(game) == []


def test_every_rotating_event_currency_is_spendable(game):
    """Startup check (required_parts.PARTS): every rotating event currency has a store chest, exchange, or entry cost."""
    assert list(required_parts._event_currency_sink(game)) == []


@pytest.mark.parametrize("group_id,name_key,coin_id,coin_cost,featured_token", NEW_CHESTS)
async def test_event_chest_sold_while_event_runs_and_can_be_bought(
    client, game, monkeypatch, group_id, name_key, coin_id, coin_cost, featured_token
):
    cat = ev.catalog(game)
    t = _event_time(cat, group_id)
    for mod in (ev, inbox_store):
        monkeypatch.setattr(mod, "_now", lambda t=t: t)

    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    chest = next((it for tab in store.tabs for it in tab.items if it.name_key == name_key), None)
    assert chest is not None, f"{name_key} missing from store while event group {group_id} is running"
    assert (chest.cost.item_id, chest.cost.count) == (coin_id, coin_cost)
    assert chest.expiry > t

    player = game.player(client.public_id)
    grant_item(player, coin_id, coin_cost)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=chest.id), pb.BuyStoreItemResponse)
    assert item_count(player, coin_id) == 0
    got = {i.id: i.count for i in res.inventory_delta.items if i.count > 0}
    assert 1 <= got[featured_token] <= 10
    gold = next(c for c in chest.item_counts if c.item_id == 13)
    assert gold.count_min <= got[13] <= gold.count_max
    assert len(got) == 5  # featured tokens, gold, runes, supporting tokens, gear

    w = next(w for w in cat.windows(t) if w.group_id == group_id)
    for mod in (ev, inbox_store):
        monkeypatch.setattr(mod, "_now", lambda end=w.end: end + 1)
    store_after = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert name_key not in [it.name_key for tab in store_after.tabs for it in tab.items]


async def test_glamorous_chest_is_the_originals(client, game, monkeypatch):
    """Seeing Spots' Glamorous Chest as the original showed it: its store card lists Cruella tokens 1-10, Beta Ability
    Runes 1-2 and Wispy Droplets 1-3, all guaranteed, for 10,000 Glamorous Coins; an opening also gave gold (5,667)
    and Yzma tokens."""
    cat = ev.catalog(game)
    t = _event_time(cat, 2021060900000001)
    for mod in (ev, inbox_store):
        monkeypatch.setattr(mod, "_now", lambda t=t: t)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    chest = next(it for tab in store.tabs for it in tab.items if it.name_key == "CR_CHEST_NAME")
    cruella, beta, wispy, yzma = 5146153709895701, 3883066061505188, 7531001555655815, 8380785602867301
    assert list(chest.highlighted_items) == [cruella, beta, wispy]
    counts = {c.item_id: (c.count_min, c.count_max, c.guaranteed) for c in chest.item_counts}
    assert counts[cruella] == (1, 10, True) and counts[beta] == (1, 2, True) and counts[wispy] == (1, 3, True)
    assert counts[13][0] <= 5667 <= counts[13][1] and yzma in counts
    assert (chest.cost.item_id, chest.cost.count) == (8392488448223413, 10000)
    assert chest.main_image == chest.box_back_asset == "store_char_2x_kingdom_villain/char_2x_kingdom_villain"
