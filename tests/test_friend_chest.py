"""The store's Friend Chest (content/store/event_store.json): Friend Coins buy gold and one card of outfit tokens."""

from __future__ import annotations

import pytest

from arcane_server.app import GAME
from arcane_server.handlers import friends, inbox_store
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

FRIEND_COINS = 1033093911628411
GOLD = 13
SHARK_MAUI, HAWAIIAN_COBRA_BUBBLES, WEDDING_CALHOUN = 130190567838733, 1016986121328974, 1463305566066865
OUTFITS = {SHARK_MAUI, HAWAIIAN_COBRA_BUBBLES, WEDDING_CALHOUN}
CHEST_TAB = 5157625726100426  # the Ultimate Chests' tab


@pytest.fixture
def game(server):
    return server.server.app[GAME]


async def _chest(client) -> pb.StoreItem:
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    tab = next(t for t in store.tabs if t.id == CHEST_TAB)
    return next(it for it in tab.items if it.name_key == "STORE_ITEM_FRIENDCHEST_NAME")


async def test_friend_chest_costs_a_day_of_gifts_from_a_full_friend_list(client, game):
    """The announcement of 2022-09-20: one Friend Chest a day with a list of 50 friends."""
    chest = await _chest(client)
    assert (chest.cost.item_id, chest.cost.count) == (FRIEND_COINS, friends.GIFT_AMOUNT * friends._friend_cap(game))
    assert not chest.purchase_limits.purchase_data


async def test_friend_chest_lists_the_odds_of_the_originals_screen(client, game):
    chest = await _chest(client)
    outfits, gold = inbox_store.pack_table(game, chest)
    assert outfits.chance == gold.chance == 1.0
    shown = {(o.item_id, o.lo): round(o.weight * 100, 2) for o in outfits.options}
    assert shown == {(i, n): pct for i in OUTFITS for n, pct in ((1, 29.33), (2, 3.33), (3, 0.67))}
    assert [(o.item_id, o.lo, o.hi, o.weight) for o in gold.options] == [(GOLD, 20000, 20000, 1.0)]


async def test_friend_chest_explains_itself_in_its_details_only(client):
    """The store card shows the name and the chest; the text (its 4 lines would cover the name) is the popup's."""
    chest = await _chest(client)
    assert not chest.subtitle_key and not chest.highlighted_items
    details = await client.call("store_item", pb.StoreItemRequest(store_item_id=chest.id), pb.StoreItemResponse)
    assert details.short_description_loc_key == "STORE_ITEM_FRIENDCHEST_DESC"


async def test_opening_a_friend_chest_gives_gold_and_one_outfits_tokens(client, game):
    chest = await _chest(client)
    player = game.player(client.public_id)
    grant_item(player, FRIEND_COINS, chest.cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=chest.id), pb.BuyStoreItemResponse)
    got = {i.id: i.count for i in res.inventory_delta.items if i.count > 0}
    assert got.pop(GOLD) == 20000
    (outfit, count), = got.items()
    assert outfit in OUTFITS and 1 <= count <= 3
    assert item_count(player, FRIEND_COINS) == 0
    broke = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=chest.id))
    assert broke.response_code != pb.OK
