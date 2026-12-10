"""The popups HOME opens on entry, and the switches that turn them off (Toggles.special_offer_popup,
Toggles.passholder_upsell_popup; the offline setup screen's "Home popups").

The client shows at most one popup per HOME entry, the first that applies: level up, passholder level up, card
unlocks, the daily login / calendar popup, ..., and last the "home_screen" placement. That placement opens the
passholder pass reminder when the season's reminder applies, else the special offer the client picks for a popup.
Both start from a placement list the server serves: the offer's special_offer_vgp_placement_triggers, gamedata
constants.passportSeasonUpsellVgpPlacementTriggers. The models below are those checks, fed with what is served.
"""

from __future__ import annotations

import dataclasses
import struct

import pytest

from arcane_server import flatbuf
from arcane_server.app import GAME
from arcane_server.handlers import special_offers as so
from arcane_server.inventory import grant_item
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.served_gamedata import served_gamedata

HOME = "home_screen"
GEMS = 31


# the setup screen's four choices (All, No offers, No pass, None): each switch must leave the other kind alone
@pytest.fixture(params=[(True, True), (False, True), (True, False), (False, False)],
                ids=["all", "no-offers", "no-pass", "none"])
def switches(request):
    return request.param


@pytest.fixture
def settings(settings, switches):
    offers, upsell = switches
    return dataclasses.replace(settings, toggles=dataclasses.replace(
        settings.toggles, special_offer_popup=offers, passholder_upsell_popup=upsell))


def special_offer_for_popup(offers: list[pb.StoreItem], placement: str, seen: dict[int, int], count: int, limit: int,
                            now: int) -> pb.StoreItem | None:
    """How the client picks the special offer for a popup: the first offer, in list order, whose placement triggers
    contain the placement and that was not seen within its frequency (or is within popup_before_expire_s of its
    expiry), while fewer than `limit` popups were shown in the cooldown window."""
    for it in offers:
        if placement not in it.special_offer_vgp_placement_triggers:
            continue
        last = seen.get(it.id)
        if count < limit and (last is None or now - last >= it.special_offer_popup_frequency_s):
            return it
        before = it.special_offer_popup_before_expire_s
        if before == 0 or (last is not None and now - last < it.special_offer_popup_frequency_s):
            continue
        if it.expiry - before <= now < it.expiry:
            return it
    return None


def upsell_placements(data: bytes) -> list[str]:
    """constants.passportSeasonUpsellVgpPlacementTriggers of the served gamedata (the client shows the reminder only
    for a placement in it, before its season / level / days-from-end checks)."""
    buf = bytes(data)
    consts = flatbuf.vector_tables(buf, flatbuf.field(buf, flatbuf.root(buf),
                                                      flatbuf.field_index("StaticGamedata", "constants")))[0]
    pos = flatbuf.field(buf, consts, flatbuf.field_index("Constants", "passportSeasonUpsellVgpPlacementTriggers"))
    if pos is None:
        return []
    vec = flatbuf.deref(buf, pos)
    n = struct.unpack_from("<I", buf, vec)[0]
    return [flatbuf.read_string(buf, vec + 4 + 4 * i) for i in range(n)]


def offers_pushed(env: pb.ResponseEnvelope) -> list[pb.SpecialOfferDynamicMessage]:
    return [pb.SpecialOfferDynamicMessage.FromString(d.payload) for d in env.dynamic_messages
            if d.type == pb.SPECIAL_OFFER_UPDATED_DYNAMIC_MESSAGE]


async def test_special_offer_popup_switch(client, switches):
    """On: a fresh player gets the first offer as the HOME popup (as the original). Off: no offer is picked for any
    placement, and the offers are still on sale in the store and can be bought."""
    popups = switches[0]
    env = await client.call_raw("store", pb.StoreRequest())
    [msg] = offers_pushed(env)
    offers = list(msg.store_items)
    assert len(offers) == 3
    now = so._now()
    picked = special_offer_for_popup(offers, HOME, {}, 0, 2, now)
    if popups:
        assert picked is not None and picked.id == offers[0].id
    else:
        assert picked is None
        assert all(not it.special_offer_vgp_placement_triggers for it in offers)
        # also at the end of an offer's run (the before-expiry path needs the placement too)
        assert special_offer_for_popup(offers, HOME, {it.id: now for it in offers}, 2, 2, max(it.expiry for it in offers) - 1) is None
    # the store still lists them, and they can be bought
    store = pb.StoreResponse.FromString(env.payload)
    tab = next(t for t in store.tabs if t.id == so.TAB_ID)
    assert [it.id for it in tab.items] == [it.id for it in offers]
    it = next(x for x in offers if not x.is_free and x.cost.item_id == GEMS)
    grant_item(client.http.server.app[GAME].player(client.public_id), GEMS, it.cost.count)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id), pb.BuyStoreItemResponse)
    assert res.inventory_delta.items


async def test_passholder_reminder_popup_switch(client, switches):
    """On: the served gamedata keeps the original's reminder placement (home_screen). Off: none, so the reminder
    shows for no placement."""
    popups = switches[1]
    served = served_gamedata(client.http.server.app[GAME], "http://127.0.0.1:28080")
    assert upsell_placements(served.data) == ([HOME] if popups else [])
