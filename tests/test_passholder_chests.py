"""The Passholder tab's Passholder Chests (passholder_chests.py): T4-T9 gear for Passholder Coins, by player level."""

from __future__ import annotations

import random

import pytest

from arcane_server import loot, passholder_chests as PC
from arcane_server.app import GAME
from arcane_server.handlers import inbox_store
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

COIN = 7707209185139104  # CURRENCY_PASSHOLDER
TAB = 2693814162969865  # the Passholder tab

pytestmark = pytest.mark.requires_client_data  # the chests' contents come from gamedata


def game_of(client):
    return client.http.server.app[GAME]


def player_of(client) -> pb.Player:
    return game_of(client).player(client.public_id)


def chests_in(store: pb.StoreResponse) -> dict[int, pb.StoreItem]:
    tab = next(t for t in store.tabs if t.id == TAB)
    return {it.id: it for it in tab.items if it.name_key == "STORE_ITEM_PASSHOLDER_CHEST_NAME"}


def tier_gear(gd, tier: int) -> tuple[set[int], set[int]]:
    """(full pieces, crafting materials) of gear tier `tier`, straight from gamedata: the pieces are the units' tier
    slots, the materials the gear in those pieces' recipes that is no slot's piece."""
    units = [u for u in gd.table("unit") if u.get("obtainable")]
    slots = {t: {s["gearItem"] for u in units for s in ((u.get("gearTiers") or [])[t - 1:t] or [{}])[0].get("slot", [])}
             for t in range(1, 13)}
    every = set().union(*slots.values())
    items = gd.by_id("inventoryItem")
    parts = {g["itemId"] for p in slots[tier] for g in (items[p].get("recipe") or {}).get("ingredients") or []
             if g["itemId"] not in every and items.get(g["itemId"], {}).get("type") == "UNIT_GEAR"}
    return slots[tier], parts


async def test_six_chests_on_the_passholder_tab_priced_in_passholder_coins(client):
    player_of(client).level = 90
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    chests = chests_in(store)
    assert sorted(it.subtitle_key for it in chests.values()) == [f"STORE_ITEM_PASSHOLDER_CHEST_T{t}_DESC"
                                                                 for t in range(4, 10)]
    for it in chests.values():
        assert (it.cost.item_id, it.cost.count) == (COIN, 1000)
        assert it.main_image == "store_chest_2x_passholder/chest_2x_passholder"


@pytest.mark.parametrize("tier,level", [(4, 10), (5, 35), (6, 50), (7, 60), (8, 70), (9, 80)])
async def test_a_chest_opens_at_its_player_level(client, tier, level):
    p = player_of(client)
    grant_item(p, COIN, 5000)
    cid = PC.chest_id(tier)
    p.level = level - 1
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert cid not in chests_in(store)  # not offered below its level
    res = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=cid))
    assert res.response_code != pb.OK
    assert item_count(p, COIN) == 5000
    p.level = level
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert cid in chests_in(store)


@pytest.mark.parametrize("tier", range(4, 10))
async def test_buying_a_chest_takes_1000_coins_and_grants_its_tiers_gear(client, tier):
    p = player_of(client)
    p.level = 90
    grant_item(p, COIN, 1500)
    pieces, parts = tier_gear(game_of(client).gamedata, tier)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=PC.chest_id(tier)),
                            pb.BuyStoreItemResponse)
    assert item_count(p, COIN) == 500
    granted = {it.id for it in res.inventory_delta.items if it.id != COIN}
    assert granted and granted <= pieces | parts
    short = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=PC.chest_id(tier)))
    assert short.response_code != pb.OK  # 500 coins left: not enough


@pytest.mark.parametrize("tier", range(4, 10))
def test_a_chest_holds_only_its_tiers_gear_mostly_materials(server, tier):
    gd = server.server.app[GAME].gamedata
    pieces, parts = tier_gear(gd, tier)
    assert pieces and parts
    table = PC.table(gd, tier)
    drops = {o.item_id for s in table for o in s.options}
    assert pieces <= drops <= pieces | parts  # every full piece can drop, and only this tier's gear
    piece_odds = sum(s.chance * sum(o.weight for o in s.options if o.item_id in pieces) for s in table)
    assert 0 < piece_odds < 0.5  # a chance of a full piece, mostly materials
    rng = random.Random(tier)
    for _ in range(200):
        assert {i for i, _ in loot.roll(table, rng)} <= pieces | parts


def test_no_two_chests_share_an_item(server):
    """A material several tiers' recipes use (a T4 piece in a T5 recipe, a T7 reagent in T8 ones) is gear of the lowest
    of them: the T5 chest does not hand out T4 gear."""
    gd = server.server.app[GAME].gamedata
    drops = {t: {o.item_id for s in PC.table(gd, t) for o in s.options} for t in range(4, 10)}
    for a in range(4, 10):
        for b in range(a + 1, 10):
            assert not drops[a] & drops[b], (a, b)


async def test_drop_rates_popup_lists_the_chests_table(client):
    player_of(client).level = 90
    res = await client.call("store_item", pb.StoreItemRequest(store_item_id=PC.chest_id(7)), pb.StoreItemResponse)
    table = PC.table(game_of(client).gamedata, 7)
    assert {o.item.item_id for g in res.grants for o in g.options} == {o.item_id for s in table for o in s.options}


def test_startup_check_passes(server):
    assert PC.problems(server.server.app[GAME]) == []
    assert inbox_store.content_problems(server.server.app[GAME]) == []
