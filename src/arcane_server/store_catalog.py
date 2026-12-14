"""Every store item the server can hand the client (one list: SYSTEMS), and the startup check that each one is
answered and sold.

A store item reaches the client in a store tab, an exchange slot, a special offer, a festival, Mystic Leap, Sorcery
Surge, Summoner Showdown or login calendar card, or a stamp card's chest. For each the client may ask its details
(store_item_info, store_item) and buy it (buy_store_item, or buy_shipment_item for an exchange slot). Each system names:
its items (from its definitions, not a time walk), the predicate of the resolver that answers for an id (the
branches of inbox_store._special_offer / _detailed_item / store_item / _buy_store_item), whether the details popup is
its own (else the pack's drop table, inbox_store.pack_table), the RPC that buys it, and why a purchase grants
nothing at once (a calendar's rewards are claimed day by day).

Checked twice: at startup (`problems`: every item has exactly one resolver and something to give) and by
tests/test_store_catalog.py, which walks what the server serves over game time (every store item in a response must
be listed here) and buys each one through the real RPCs (paying must grant something). A new kind of store item adds
its system here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game

BUY_STORE_ITEM = "buy_store_item"
BUY_SHIPMENT_ITEM = "buy_shipment_item"


@dataclass(frozen=True)
class System:
    name: str
    items: Callable[["Game"], Iterable[pb.StoreItem]]  # every item it can hand out, unpersonalised
    owns: Callable[["Game", int], bool]  # its resolver answers for this store item id
    buy: str  # BUY_STORE_ITEM, BUY_SHIPMENT_ITEM, or "" (never bought: `granted` says how it is given)
    own_details: bool = False  # store_item answers from the module, not from the drop table
    deferred: str = ""  # why paying grants nothing at once
    granted: str = ""  # how an item that is never bought reaches the player


def _store_items(game: "Game") -> Iterable[pb.StoreItem]:
    """The store's tabs (captured, content items, gear bundles, Passholder Chests, VIP cards, passes, the Ad Chest)
    and the tutorial pack."""
    from arcane_server import tutorial
    from arcane_server.handlers import inbox_store

    yield from inbox_store._store_index(inbox_store.rules_of(game)).values()
    yield tutorial.tutorial_pack(inbox_store._ultimate_chest(inbox_store.rules_of(game)))


def _owns_store(game: "Game", sid: int) -> bool:
    from arcane_server import tutorial
    from arcane_server.handlers import inbox_store

    return sid in inbox_store._store_index(inbox_store.rules_of(game)) or sid == tutorial.TUTORIAL_PACK_ID


def _exchange_slot_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import inbox_store

    for sh in inbox_store._exchange_templates(game):
        for slot in sh.items:
            if slot.HasField("store_item"):
                yield slot.store_item


def _owns_exchange(game: "Game", sid: int) -> bool:
    """inbox_store._exchange_pack: an exchange slot's pack that is not a store item."""
    from arcane_server.handlers import inbox_store

    return (sid not in inbox_store._store_index(inbox_store.rules_of(game))
            and any(it.id == sid for it in _exchange_slot_items(game)))


def _special_offer_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import special_offers

    return (o.item for o in special_offers.offers())


def _festival_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import festivals

    return (festivals._item(f, p, 0) for f in festivals.FESTIVALS for p in f.packs)


def _mystic_leap_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import mystic_leap

    return (mystic_leap.store_item(game.gamedata, b, 0, False) for b in mystic_leap.BUNDLES)


def _sorcery_surge_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import sorcery_surge

    return (sorcery_surge.store_item(game.gamedata, p, pb.Player(), False) for p in sorcery_surge.PACKS)


def _showdown_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import showdown_store

    return (showdown_store.store_item(game, p, 0, 0) for p in showdown_store.packs())


def _calendar_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import login_calendars as lc

    return (lc.store_item(game.gamedata, lc._sale(c, 2024, 1)) for c in lc.CALENDARS)


def _stamp_ids(game: "Game") -> set[int]:
    from arcane_server.handlers import stamps

    cards = stamps.catalog(game).cards.values()
    return {c.chest for c in cards} | {s.reward for c in cards for s in c.slots if s.reward}


def _stamp_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import stamps

    for sid in sorted(_stamp_ids(game)):
        if (it := stamps.reward_item(game, sid)) is not None:
            yield it


def _arena_pack_items(game: "Game") -> Iterable[pb.StoreItem]:
    from arcane_server.handlers import arena_pack

    return (arena_pack.store_item(game.gamedata, k, arena_pack._now()) for k in arena_pack.KINDS)


def _module_predicate(module: str, name: str) -> Callable[["Game", int], bool]:
    def owns(game: "Game", sid: int) -> bool:
        import importlib

        return getattr(importlib.import_module(f"arcane_server.handlers.{module}"), name)(sid)

    return owns


SYSTEMS: tuple[System, ...] = (
    System("store", _store_items, _owns_store, BUY_STORE_ITEM),
    System("exchanges", _exchange_slot_items, _owns_exchange, BUY_SHIPMENT_ITEM),
    System("special_offers", _special_offer_items, _module_predicate("special_offers", "is_offer"), BUY_STORE_ITEM),
    System("festivals", _festival_items, _module_predicate("festivals", "is_pack"), BUY_STORE_ITEM),
    System("mystic_leap", _mystic_leap_items, _module_predicate("mystic_leap", "is_item"), BUY_STORE_ITEM,
           own_details=True),
    System("sorcery_surge", _sorcery_surge_items, _module_predicate("sorcery_surge", "is_item"), BUY_STORE_ITEM,
           own_details=True),
    System("showdown_store", _showdown_items, _module_predicate("showdown_store", "is_item"), BUY_STORE_ITEM),
    System("arena_pack", _arena_pack_items, _module_predicate("arena_pack", "is_item"), BUY_STORE_ITEM),
    System("login_calendars", _calendar_items, _module_predicate("login_calendars", "is_item"), BUY_STORE_ITEM,
           deferred="a calendar's rewards are claimed day by day (claim_daily_reward, handlers/home.py)"),
    System("stamps", _stamp_items, lambda game, sid: sid in _stamp_ids(game), "",
           granted="opened by the stamp card as its stamps are earned (stamps.after_purchase)"),
)
BY_NAME = {s.name: s for s in SYSTEMS}


def owners(game: "Game", sid: int) -> list[str]:
    return [s.name for s in SYSTEMS if s.owns(game, sid)]


def items(game: "Game") -> dict[int, tuple[System, pb.StoreItem]]:
    """Every store item the server can hand out, by id: the system that lists it first and its definition."""
    out: dict[int, tuple[System, pb.StoreItem]] = {}
    for s in SYSTEMS:
        for it in s.items(game):
            out.setdefault(it.id, (s, it))
    return out


def problems(game: "Game") -> list[str]:
    """Startup check: every listed store item is answered by exactly one resolver, and has contents to show and
    give (a non-empty drop table, or the module's own details)."""
    from arcane_server.handlers import inbox_store

    out = []
    for s in SYSTEMS:
        if bool(s.buy) == bool(s.granted):
            out.append(f"store_catalog system {s.name!r}: name the RPC that buys its items (buy) or, for items that "
                       "are never bought, how they are given (granted)")
        for it in {it.id: it for it in s.items(game)}.values():
            label = f"store item {it.id} {it.name_key} ({s.name})"
            who = owners(game, it.id)
            if len(who) != 1:
                out.append(f"{label} is answered by {', '.join(who) or 'no resolver'}: store_item_info, store_item and "
                           f"{s.buy or 'its grant'} need exactly one; make the system's predicate in "
                           "store_catalog.SYSTEMS match the branch of inbox_store (_special_offer, store_item, "
                           "_buy_store_item) that answers for it, or give the item its own id")
            if s.own_details:
                continue
            table = inbox_store.pack_table(game, it)
            if not table or any(not slot.options for slot in table):
                out.append(f"{label} has no contents: buying it would take the price and grant nothing, and its "
                           "details popup would be empty; give it item_counts, stated odds (content/store/"
                           "event_store.json `odds`) or, for an exchange slot's pack, content/store/exchange_packs.json")
    return out
