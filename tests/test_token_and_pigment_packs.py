"""The Pumbaa Pack and the pigment packs (content/store/event_store.json), as players' screenshots of 2024 show them."""

from __future__ import annotations

import pytest

from arcane_server.app import GAME
from arcane_server.handlers import inbox_store
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

GEMS = 31
PUMBAA_TOKENS, VERMILLION, CERULEAN = 262076253003567, 1548088886590623, 1221031952295618
# name key -> (item, fewest, most, price in gems, purchases a day (0: no limit))
PACKS = {
    "STORE_ITEM_PUMBAA_BUNDLE_GEMS_NAME": (PUMBAA_TOKENS, 5, 330, 1000, 0),
    "STORE_ITEM_SPELL_UPGRADE_B_GACHA_NAME": (VERMILLION, 50, 500, 400, 5),
    "STORE_ITEM_SPELL_UPGRADE_C_GACHA_NAME": (CERULEAN, 25, 250, 600, 5),
}


@pytest.fixture
def game(server):
    return server.server.app[GAME]


async def _pack(client, name: str) -> pb.StoreItem:
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    found = [it for tab in store.tabs for it in tab.items if it.name_key == name]
    assert len(found) == 1, name
    return found[0]


@pytest.mark.parametrize("name", PACKS)
async def test_pack_has_the_originals_price_range_and_limit(client, name):
    item, lo, hi, price, daily = PACKS[name]
    it = await _pack(client, name)
    assert (it.cost.item_id, it.cost.count) == (GEMS, price)
    assert [(c.item_id, c.count_min, c.count_max) for c in it.item_counts] == [(item, lo, hi)]
    assert list(it.highlighted_items) == [item]  # the card shows the item with its range
    assert [(d.granularity, d.remaining_purchases) for d in it.purchase_limits.purchase_data] == (
        [(pb.DAY_PURCHASE_LIMIT_GRANULARITY, daily)] if daily else [])


@pytest.mark.parametrize(("name", "ink"), [("STORE_ITEM_SPELL_UPGRADE_B_GACHA_NAME", "vermillion"),
                                           ("STORE_ITEM_SPELL_UPGRADE_C_GACHA_NAME", "cerulean")])
async def test_pigment_pack_card_shows_the_originals_three_bottles(client, name, ink):
    it = await _pack(client, name)
    art = f"store_material_2x_{ink}_ink_m/material_2x_{ink}_ink_m"
    assert (it.main_image, it.box_back_asset) == (art, art)


async def test_pumbaa_pack_drops_like_the_originals_token_packs(client, game):
    """Most packs hold about ten tokens and few hold hundreds: never an even draw over 5-330."""
    (slot,) = inbox_store.pack_table(game, await _pack(client, "STORE_ITEM_PUMBAA_BUNDLE_GEMS_NAME"))
    counts = {o.lo: o.weight for o in slot.options}
    assert slot.chance == 1.0 and min(counts) == 5 and max(counts) == 330
    assert sum(counts.values()) == pytest.approx(1.0, abs=1e-6)
    assert sum(w for n, w in counts.items() if n <= 15) > 0.9 and counts[330] < 0.001


@pytest.mark.parametrize("name", [n for n in PACKS if "SPELL_UPGRADE" in n])
async def test_pigment_packs_drop_like_a_token_pack_of_the_same_span(client, game, name):
    """The most is ten times the fewest, as in the original's 8-80 token pack: most packs stay near the low end."""
    _, lo, hi, _, _ = PACKS[name]
    (slot,) = inbox_store.pack_table(game, await _pack(client, name))
    counts = {o.lo: o.weight for o in slot.options}
    assert min(counts) == lo and max(counts) == hi and sum(counts.values()) == pytest.approx(1.0, abs=1e-6)
    assert sum(w for n, w in counts.items() if n <= 2 * lo) > 0.9 and counts[hi] < 0.01


@pytest.mark.parametrize("name", PACKS)
async def test_buying_a_pack_gives_its_item(client, game, name):
    item, lo, hi, price, daily = PACKS[name]
    it = await _pack(client, name)
    player = game.player(client.public_id)
    for _ in range(daily or 1):
        grant_item(player, GEMS, price)
        gems, had = item_count(player, GEMS), item_count(player, item)
        res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id), pb.BuyStoreItemResponse)
        assert lo <= sum(i.count for i in res.inventory_delta.items if i.id == item) <= hi
        assert item_count(player, GEMS) == gems - price and lo <= item_count(player, item) - had <= hi
    if daily:
        grant_item(player, GEMS, price)
        sold_out = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id))
        assert sold_out.response_code != pb.OK
