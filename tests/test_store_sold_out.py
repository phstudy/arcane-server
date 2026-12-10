"""A store card the client shows OUT OF STOCK cannot be bought from the client either.

The client keeps a card's buy button working whatever its purchase counts say: only a cooldown
(PurchaseLimits.limit_elapsed_timestamp in the future, StoreExtensions.IsLimited) turns it into a timer and refuses the
tap (client_model.purchase_limited). So every card whose limit is used up must carry the time it can be bought again
(the next reset, the end of the offer's run, the season's end), or leave the store when it never comes back. The
original did that for its daily limits (the free ad chest at 10 / 10: cooldown to the next day). Checked here
over every item every store surface serves (the store's tabs, the special offers message, buy responses), each bought
through the real buy path until the server refuses it.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import pytest
import time_machine

from arcane_server.app import GAME
from arcane_server.inventory import grant_item
from arcane_server.proto import serverproto_pb2 as pb

from client_model import purchase_limited, store_bottom_label

MAX_BUYS = 12  # more than any limit the store sells with
LEVEL = 70  # every Sorcery Surge series and Mystic Leap unlocked
# game dates covering every store surface, each with the tabs (item size or name) it must serve: the store's own tabs,
# special offers, Sorcery Surge pages, login calendars, festival packs, Passholder packs (every date); Mystic Leap's
# December and March runs; a Summoner Showdown season's store
ALWAYS = {pb.SPECIAL_OFFER_STORE_ITEM_SIZE, pb.HYPER_DRIVE, pb.MEDIUM_STORE_ITEM_SIZE, "STORE_TAB_NAME_PASSORT",
          pb.SQUARE_STORE_ITEM_SIZE, pb.THIN_STORE_ITEM_SIZE}
DATES = {datetime(2026, 11, 18, 12, tzinfo=UTC): ALWAYS,
         datetime(2026, 12, 20, 12, tzinfo=UTC): ALWAYS | {pb.MAGIC_LEAP, "LTA_STORE_TITLE"},
         datetime(2027, 3, 10, 12, tzinfo=UTC): ALWAYS | {pb.MAGIC_LEAP}}


def _offers(env: pb.ResponseEnvelope) -> list[pb.StoreItem]:
    return [it for d in env.dynamic_messages if d.type == pb.SPECIAL_OFFER_UPDATED_DYNAMIC_MESSAGE
            for it in pb.SpecialOfferDynamicMessage.FromString(d.payload).store_items]


def _served(store: pb.StoreResponse, offers: list[pb.StoreItem]) -> list[tuple[str, pb.StoreItem]]:
    """Every card the client can show. A HYPER_DRIVE_GROUP tab's items are never listed (the selected page's are)."""
    return [(f"tab {t.id} ({t.name_key})", it) for t in store.tabs if t.item_size != pb.HYPER_DRIVE_GROUP
            for it in t.items] + [
        ("special offers message", it) for it in offers]


def _problems(where: str, items: list[tuple[str, pb.StoreItem]]) -> list[str]:
    now = time.time()
    return [f"{where}: {surface}: {it.name_key} ({it.id}) shows OUT OF STOCK but its buy button still buys "
            f"(limit_elapsed_timestamp {it.purchase_limits.limit_elapsed_timestamp})"
            for surface, it in items
            if store_bottom_label(it) == "OUT OF STOCK" and not purchase_limited(it.purchase_limits, now)]


@pytest.mark.parametrize("when", DATES, ids=lambda d: d.date().isoformat())
async def test_out_of_stock_cards_cannot_be_bought(client, when):
    with time_machine.travel(when, tick=False):
        await _buy_everything_and_check(client, DATES[when])


async def _buy_everything_and_check(client, sizes: set[int | str]):
    game = client.http.server.app[GAME]
    player = game.player(client.public_id)
    player.level = LEVEL
    env = await client.call_raw("store", pb.StoreRequest())
    store = pb.StoreResponse.FromString(env.payload)
    offers = _offers(env)
    missing = sizes - {k for t in store.tabs if t.items for k in (t.item_size, t.name_key)}
    assert not missing, f"no tab {missing} served (item sizes / names): the test lost a store surface"
    for _, it in _served(store, offers):
        if it.cost.item_id:
            grant_item(player, it.cost.item_id, it.cost.count * MAX_BUYS)
        for c in it.override_costs:
            grant_item(player, c.item_id, c.count * MAX_BUYS)
    game.save(client.public_id)

    problems, bought = [], 0
    for surface, it in _served(store, offers):
        if not it.purchase_limits.purchase_data:
            continue
        for _ in range(MAX_BUYS):
            res = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id))
            if res.response_code != pb.OK:
                break
            bought += 1
            r = pb.BuyStoreItemResponse.FromString(res.payload)
            still = _served(r.refreshed_store, _offers(res))
            if any(x.id == it.id for _, x in still):  # a card that left the store has no button left
                after = pb.StoreItem(id=it.id, name_key=it.name_key, purchase_limits=r.purchase_limits)
                problems += _problems("buy response purchase_limits", [(surface, after)])
            problems += _problems("buy response refreshed_store / message", still)
    assert bought, "nothing could be bought: the test no longer exercises the store"

    env = await client.call_raw("store", pb.StoreRequest())
    problems += _problems("store after buying everything", _served(pb.StoreResponse.FromString(env.payload),
                                                                     _offers(env)))
    assert not problems, "\n".join(sorted(set(problems)))
