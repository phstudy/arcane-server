"""Every tab the store serves can be opened from the store's tab column (#24: special offers popped up on home but
could not be found in the store afterwards).

The column, as the client builds it: the served tabs that are not hidden, sorted, except the page tabs that only open
through their group's column entry: special offer pages (item size 5) and Mystic Leap pages (10) through the special
offer group (9), Sorcery Surge pages (11) through its group (12). The client drops a tab without items, so a group
entry needs items of its own. A page whose group entry is missing cannot be reached at all."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import time_machine

from arcane_server.app import GAME
from arcane_server.handlers import mystic_leap
from arcane_server.proto import serverproto_pb2 as pb

GROUP_OF = {pb.SPECIAL_OFFER_STORE_ITEM_SIZE: pb.SPECIAL_OFFER_GROUP_STORE_ITEM_SIZE,
            pb.MAGIC_LEAP: pb.SPECIAL_OFFER_GROUP_STORE_ITEM_SIZE,
            pb.HYPER_DRIVE: pb.HYPER_DRIVE_GROUP}


def unreachable(store: pb.StoreResponse) -> list[str]:
    shown = [t for t in store.tabs if t.items and not t.hidden]
    column = {t.item_size for t in shown if t.item_size not in GROUP_OF}
    return [f"{t.name_key} (tab {t.id}, item size {pb.StoreItemSize.Name(t.item_size)})"
            for t in shown if t.item_size in GROUP_OF and GROUP_OF[t.item_size] not in column]


async def test_every_served_tab_opens_from_the_column(client):
    game = client.http.server.app[GAME]
    game.player(client.public_id).level = mystic_leap.PLAYER_LEVEL  # Mystic Leap on sale for this player too
    start = datetime(2026, 12, 20, 12, tzinfo=UTC)  # a Mystic Leap sale runs
    sizes: set[int] = set()
    for day in range(0, 40, 3):  # through the special offers' rotation
        with time_machine.travel(start + timedelta(days=day), tick=False):
            store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
        sizes |= {t.item_size for t in store.tabs if t.items}
        assert not unreachable(store), (day, unreachable(store))
    # the check covered every kind of page tab
    assert {pb.SPECIAL_OFFER_STORE_ITEM_SIZE, pb.MAGIC_LEAP, pb.HYPER_DRIVE} <= sizes, sizes
