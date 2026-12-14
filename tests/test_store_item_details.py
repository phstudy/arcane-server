"""The details popup (store_item) of every store item the server can serve: the store's tabs over a quarter of game
days (event, festival and special-offer packs come and go), every special offer, festival pack and Mystic Leap bundle.
The client's details popup selects the first entry of the list its branch shows: a Mystic Leap bundle
(StorePackType MagicLeapBundle) the units of upgrade_units, every other pack the drop slots (grants) and their
options. An empty list there crashed the client (index out of range; the phone's 2026-11-20 crash on the Kingdom
Villains bundle)."""

from __future__ import annotations

import time

import pytest

from arcane_server.handlers import events as ev, festivals, inbox_store, mystic_leap, special_offers
from arcane_server.proto import serverproto_pb2 as pb

DAY = 86400


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


def store_items(res: pb.StoreResponse):
    for t in res.tabs:
        yield from t.items
        yield from t.showcase_items
        if t.HasField("showcase_item"):
            yield t.showcase_item
        for s in t.shelves:
            yield from s.items


def problem(it: pb.StoreItem, d: pb.StoreItemResponse) -> str | None:
    if it.store_pack_type == mystic_leap.PACK_TYPE:
        if not d.upgrade_units:
            return "a Mystic Leap bundle without upgrade_units"
        return None
    if not d.grants:
        return "no drop slots"
    if any(not g.options for g in d.grants):
        return "a drop slot without options"
    return None


async def test_every_served_item_has_details_the_client_can_show(client, game, monkeypatch):
    game.player(client.public_id).level = 80  # Mystic Leap needs level 70
    seen: dict[int, tuple[pb.StoreItem, int]] = {}
    start = int(time.time())
    for d in range(0, 3 * 42, 2):  # one Mystic Leap period and more
        t = start + d * DAY
        for mod in (ev, inbox_store, festivals, special_offers, mystic_leap):
            monkeypatch.setattr(mod, "_now", lambda t=t: t)
        res = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
        for it in store_items(res):
            seen.setdefault(it.id, (it, t))
    assert {b.id for b in mystic_leap.BUNDLES} <= set(seen)
    bad = []
    for iid, (it, t) in seen.items():
        for mod in (ev, inbox_store, festivals, special_offers, mystic_leap):
            monkeypatch.setattr(mod, "_now", lambda t=t: t)
        d = await client.call("store_item", pb.StoreItemRequest(store_item_id=iid), pb.StoreItemResponse)
        if (p := problem(it, d)) is not None:
            bad.append(f"{iid} {it.name_key}: {p}")
    assert bad == []


async def test_mystic_leap_details_show_each_character_after_the_leap(client, game, monkeypatch):
    p = game.player(client.public_id)
    p.level = 80
    b = mystic_leap.BUNDLES[0]
    t = mystic_leap.sale_window(2025, mystic_leap.SALES[0])[0] + DAY
    monkeypatch.setattr(mystic_leap, "_now", lambda: t)
    d = await client.call("store_item", pb.StoreItemRequest(store_item_id=b.id), pb.StoreItemResponse)
    assert [u.definition_id for u in d.upgrade_units] == list(b.units)
    assert all(u.rarity >= mystic_leap.RARITY and u.level >= mystic_leap.LEVEL for u in d.upgrade_units)
    assert d.title_loc_key == f"STORE_ITEM_MAGIC_LEAP_{b.key}_NAME"


# --- exchange packs: exchange slots that sell a store pack (the Tower Exchange's SPELLS PACK V) ------------------------

def _pack_slots(res: pb.ShipmentsResponse) -> list[tuple[pb.Shipment, pb.ShipmentItem]]:
    return [(s, i) for s in res.shipments for i in s.items if i.HasField("store_item")]


async def test_every_exchange_pack_has_details_and_contents(client, game):
    """Tapping an exchange slot that sells a store pack opens the details popup, which asks store_item for the pack:
    an error there closes the popup without a word (the tap did nothing). Buying it opens the pack: it must grant
    more than it costs, never just take the tokens."""
    from test_inbox_store import delta_map, set_count

    res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    slots = _pack_slots(res)
    assert slots, "no exchange sells a store pack any more: drop or retarget this test"
    for sh, slot in slots:
        sid = slot.store_item.id
        d = await client.call("store_item", pb.StoreItemRequest(store_item_id=sid), pb.StoreItemResponse)
        assert (p := problem(slot.store_item, d)) is None, f"{sh.def_id} {slot.store_item.name_key}: {p}"
        info = await client.call("store_item_info", pb.StoreItemInfoRequest(store_item_id=sid), pb.StoreItemInfoResponse)
        assert info.item.id == sid
    for sh, slot in slots:
        if slot.is_locked or sh.is_locked:
            continue
        set_count(client, slot.cost.item_id, slot.cost.count)
        bought = await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id),
                                   pb.BuyShipmentItemResponse)
        got = delta_map(bought.inventory_delta)
        assert got.pop(slot.cost.item_id, 0) == -slot.cost.count
        assert got and all(n > 0 for n in got.values()), f"{slot.store_item.name_key} paid and granted nothing"


SPELLS_PACK_V = 2949103004942903
TOWER_EXCHANGE = 7222274832165827


def test_spells_pack_v_is_five_tokens_of_the_exchange_spells(game):
    """SPELLS PACK V (content/store/exchange_packs.json): 5 tokens, each one of the 19 spells the same exchange sells
    alone, at equal odds."""
    sh = inbox_store._shipment_templates(game.gamedata)[TOWER_EXCHANGE]
    spells = {i.item.item_id for i in sh.items if i.HasField("item")
              and game.gamedata.by_id("inventoryItem")[i.item.item_id].get("type") == "SPELL_MATERIAL"}
    assert len(spells) == 19
    it = next(i.store_item for i in sh.items if i.store_item.id == SPELLS_PACK_V)
    table = inbox_store.pack_table(game, it)
    assert len(table) == 5 and all(s.chance == 1.0 for s in table)
    for s in table:
        assert {o.item_id for o in s.options} == spells
        assert all((o.lo, o.hi) == (1, 1) and o.weight == pytest.approx(1 / 19) for o in s.options)


async def test_exchange_pack_without_contents_is_refused_without_charge(client, game, monkeypatch):
    """A pack the server has no contents for is not sold: an error, the tokens kept (not paid for nothing)."""
    from test_inbox_store import set_count

    from arcane_server.inventory import item_count

    monkeypatch.setattr(inbox_store, "pack_table", lambda g, it: [])
    res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    sh, slot = next((s, i) for s, i in _pack_slots(res) if not i.is_locked and not s.is_locked)
    set_count(client, slot.cost.item_id, slot.cost.count)
    raw = await client.call_raw("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id))
    assert raw.response_code != pb.OK
    assert item_count(game.player(client.public_id), slot.cost.item_id) == slot.cost.count
    after = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    assert not next(i for s in after.shipments for i in s.items if i.id == slot.id).purchased


def test_startup_check_names_an_exchange_pack_without_contents(game, monkeypatch):
    monkeypatch.setattr(inbox_store, "_exchange_pack_contents", lambda: {})
    probs = inbox_store.exchange_pack_problems(game)
    assert any(str(SPELLS_PACK_V) in p and inbox_store.EXCHANGE_PACKS in p for p in probs), probs
    monkeypatch.undo()
    assert inbox_store.exchange_pack_problems(game) == []
