"""The one rule for a store item whose purchase limit is used up, applied to everything the store serves.

The client shows a used-up limit as "OUT OF STOCK" (StoreItemWidget.SetPurchaseLimits: remaining_purchases - count
< 1) but keeps the card's buy button working: only a cooldown, `purchase_limits.limit_elapsed_timestamp` still in the
future (StoreExtensions.IsLimited), turns the button into a timer and refuses the tap. The original server sent its
used-up daily limits that way (the free ad chest at 10 / 10: cooldown to the next day). So a used-up item
gets a cooldown until it can be bought again: the day / week reset (set where those limits are counted), else the end
of the card's own run (`expiry`: an offer's appearance, a sale, a season); a limit that never resets and a card that
never ends leaves the store, as a bought first-time bonus pack and a taken login calendar do.

Applied where items leave the server: inbox_store.player_store (the store and every buy's refreshed_store),
special_offers.player_items (the SPECIAL_OFFER_UPDATED message), inbox_store.buy_store_item (the response's
purchase_limits). tests/test_store_sold_out.py buys every served item until refused and checks the client side.
"""

from __future__ import annotations

from collections.abc import Iterable

from arcane_server.proto import serverproto_pb2 as pb

NO_LIMIT_TS = 18446744011573954816  # the original's "no cooldown" limit_elapsed_timestamp (reads as long past)


def sold_out(limits: pb.PurchaseLimits) -> bool:
    """Any of the item's limits used up (the server refuses the next purchase)."""
    return any(d.count >= d.remaining_purchases for d in limits.purchase_data)


def on_cooldown(limits: pb.PurchaseLimits, now: int) -> bool:
    ts = limits.limit_elapsed_timestamp
    return ts != NO_LIMIT_TS and ts > now


def settle(it: pb.StoreItem, now: int) -> bool:
    """Give a used-up item its cooldown (to its own end). False: it never comes back and must leave the store."""
    lim = it.purchase_limits
    if not sold_out(lim) or on_cooldown(lim, now):
        return True
    if it.expiry > now:
        lim.limit_elapsed_timestamp = it.expiry
        return True
    return False


def settled(items: Iterable[pb.StoreItem], now: int) -> list[pb.StoreItem]:
    return [it for it in items if settle(it, now)]


def settle_store(store: pb.StoreResponse, now: int) -> None:
    """Every listed tab. A HYPER_DRIVE_GROUP tab's items are never listed (the client shows the selected page's) but
    the client drops the group without them, so they stay as they are. A tab left without items goes too."""
    emptied = set()
    for tab in store.tabs:
        if tab.item_size == pb.HYPER_DRIVE_GROUP:
            continue
        keep = [pb.StoreItem.FromString(it.SerializeToString()) for it in tab.items if settle(it, now)]
        if len(keep) != len(tab.items):
            del tab.items[:]
            tab.items.extend(keep)
            if not keep:
                emptied.add(tab.id)
    if emptied:
        tabs = [pb.StoreTab.FromString(t.SerializeToString()) for t in store.tabs if t.id not in emptied]
        del store.tabs[:]
        store.tabs.extend(tabs)
