"""store_catalog: the list of every store item the server hands out is complete, and buying each one through the
real RPCs either grants something or is refused without a charge.

The details-popup test (test_store_item_details.py) walks only the `store` RPC and never buys; the Tower Exchange's
SPELLS PACK V (an exchange slot's pack) slipped past it: its details were NOT_FOUND and buying it took 1,750 tower
coins for nothing. This test walks every response that carries store items (store, shipments, the Ad Chest offer,
the carousel) over a quarter of game days, and for each item first seen calls store_item_info, store_item and the
system's buy RPC at that time."""

from __future__ import annotations

import time

import pytest
from google.protobuf.message import Message

from arcane_server import clock, store_catalog
from arcane_server.handlers import inbox_store
from arcane_server.proto import serverproto_pb2 as pb

DAY = 86400
PLENTY = 10**9


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


def test_startup_check_passes(game):
    assert store_catalog.problems(game) == []


def test_every_system_names_how_its_items_are_given():
    assert all(bool(s.buy) != bool(s.granted) for s in store_catalog.SYSTEMS)


def test_startup_check_names_a_store_item_without_contents(game, monkeypatch):
    ex = next(it for it in store_catalog.BY_NAME["exchanges"].items(game))
    real = inbox_store.pack_table
    monkeypatch.setattr(inbox_store, "pack_table", lambda g, it: [] if it.id == ex.id else real(g, it))
    out = store_catalog.problems(game)
    assert [p for p in out if str(ex.id) in p] == [
        f"store item {ex.id} {ex.name_key} (exchanges) has no contents: buying it would take the price and grant "
        "nothing, and its details popup would be empty; give it item_counts, stated odds (content/store/"
        "event_store.json `odds`) or, for an exchange slot's pack, content/store/exchange_packs.json"]


def test_startup_check_names_an_item_no_resolver_answers(game, monkeypatch):
    system = store_catalog.BY_NAME["festivals"]
    monkeypatch.setattr(store_catalog, "SYSTEMS", tuple(
        store_catalog.System(s.name, s.items, (lambda g, sid: False) if s is system else s.owns, s.buy, s.own_details,
                             s.deferred, s.granted) for s in store_catalog.SYSTEMS))
    out = store_catalog.problems(game)
    assert out and all("(festivals) is answered by no resolver" in p for p in out)


# --- the walk over what the server serves ---------------------------------------------------------------------------


def served_ids(msg: Message) -> set[int]:
    """Every store item a response hands the client: StoreItem messages and store_item_id fields, at any depth."""
    out: set[int] = set()
    if isinstance(msg, pb.StoreItem):
        out.add(msg.id)
    for field, value in msg.ListFields():
        if field.name == "store_item_id" and field.type == field.TYPE_UINT64:
            out.add(value)
        if field.type != field.TYPE_MESSAGE:
            continue
        for v in (value if field.is_repeated else [value]):
            if isinstance(v, Message):
                out |= served_ids(v)
    return out


def at(t: int) -> None:
    clock.install(clock.GameClock(anchor_real=int(time.time()), anchor_game=t, speed=1))


async def serve(client) -> dict[str, Message]:
    return {
        "store": await client.call("store", pb.StoreRequest(), pb.StoreResponse),
        "shipments": await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse),
        "rv_free_pack": await client.call("get_rv_free_pack_item", pb.GetRVFreePackItemRequest(),
                                          pb.GetRVFreePackItemResponse),
        "carousel": await client.call("get_carousel_items", pb.CarouselItemsRequest(), pb.CarouselItemsResponse),
    }


def cost_of(sid: int, responses: dict[str, Message]) -> tuple[int, int] | None:
    for res in responses.values():
        for it in _store_items(res):
            if it.id == sid and it.HasField("cost"):
                return it.cost.item_id, it.cost.count
    for sh in responses["shipments"].shipments:
        for slot in sh.items:
            if slot.HasField("store_item") and slot.store_item.id == sid:
                return slot.cost.item_id, slot.cost.count
    return None


def _store_items(msg: Message):
    if isinstance(msg, pb.StoreItem):
        yield msg
    for field, value in msg.ListFields():
        if field.type == field.TYPE_MESSAGE:
            for v in (value if field.is_repeated else [value]):
                yield from _store_items(v)


def inventory(p: pb.Player) -> dict[int, int]:
    return {i.id: i.count for i in p.item_inventory}


def gained(before: pb.Player, after: pb.Player, cost_item: int | None) -> bool:
    """Something besides the price changed hands: an item (other than the cost) went up, a unit was added or
    changed, VIP or a pass started."""
    a, b = inventory(before), inventory(after)
    if any(n > a.get(i, 0) for i, n in b.items() if i != cost_item):
        return True
    if [u.SerializeToString() for u in before.unit_inventory] != [u.SerializeToString() for u in after.unit_inventory]:
        return True
    # energy_trackers: only when each energy last regenerated (moves with the clock); the energy itself is an item
    keep = ("item_inventory", "unit_inventory", "activities", "next_free_store_item_timestamp", "energy_trackers")
    x, y = pb.Player(), pb.Player()
    x.CopyFrom(before)
    y.CopyFrom(after)
    for f in keep:
        x.ClearField(f)
        y.ClearField(f)
    return x.SerializeToString(deterministic=True) != y.SerializeToString(deterministic=True)


async def call(client, rpc_name: str, req: Message, response_type):
    """The response, or the error text when the server refused."""
    env = await client.call_raw(rpc_name, req)
    if env.response_code != pb.OK:
        return f"{rpc_name}: {env.response_code} {env.error_message}"
    return response_type.FromString(env.payload)


async def buy(client, system: store_catalog.System, sid: int, responses: dict[str, Message]):
    if system.buy == store_catalog.BUY_SHIPMENT_ITEM:
        slot = next(slot for sh in responses["shipments"].shipments for slot in sh.items
                    if slot.HasField("store_item") and slot.store_item.id == sid)
        return await call(client, "buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=slot.id),
                          pb.BuyShipmentItemResponse)
    return await call(client, "buy_store_item", pb.BuyStoreItemRequest(store_item_id=sid), pb.BuyStoreItemResponse)


async def check_item(client, game, sid: int, responses: dict[str, Message]) -> str | None:
    """Details and a purchase of store item `sid` as the client asks them; the problem, or None."""
    system = store_catalog.BY_NAME[store_catalog.owners(game, sid)[0]]
    info = await call(client, "store_item_info", pb.StoreItemInfoRequest(store_item_id=sid), pb.StoreItemInfoResponse)
    if isinstance(info, str):
        return info
    if info.item.id != sid:
        return f"store_item_info answered {info.item.id}"
    d = await call(client, "store_item", pb.StoreItemRequest(store_item_id=sid), pb.StoreItemResponse)
    if isinstance(d, str):
        return d
    if not (d.upgrade_units if system.own_details and system.name == "mystic_leap" else d.grants):
        return "store_item has no contents"
    if not system.buy:
        return None
    p = game.player(client.public_id)
    cost = cost_of(sid, responses)
    for item in {c.item_id for c in info.item.override_costs} | ({cost[0]} if cost else set()):
        _give(p, item)
    before = pb.Player()
    before.CopyFrom(p)
    res = await buy(client, system, sid, responses)
    after = game.player(client.public_id)
    if isinstance(res, str):  # refused (not offered now, a limit, a lock): fine when nothing was taken
        return f"{res}, yet the inventory changed" if inventory(after) != inventory(before) else None
    paid = cost is not None and inventory(after).get(cost[0], 0) < inventory(before).get(cost[0], 0)
    if paid and not gained(before, after, cost[0]) and not system.deferred:
        return f"paid {cost[1]} of {cost[0]} and was given nothing"
    return None


def _give(p: pb.Player, item: int) -> None:
    for i in p.item_inventory:
        if i.id == item:
            i.count = PLENTY
            return
    p.item_inventory.add(id=item, count=PLENTY)


async def test_every_served_store_item_is_listed_and_buying_it_gives_something(client, game):
    p = game.player(client.public_id)
    p.level = 90  # Mystic Leap (70), Sorcery Surge, Summoner Showdown, Passholder Chests unlock by level
    listed = store_catalog.items(game)
    seen: set[int] = set()
    unlisted: dict[int, str] = {}
    bad: list[str] = []
    start = clock.now()
    for d in range(0, 3 * 42, 2):  # a quarter: one Mystic Leap period and more, festivals, special offers
        at(start + d * DAY)
        responses = await serve(client)
        for name, res in responses.items():
            for sid in sorted(served_ids(res) - seen):
                seen.add(sid)
                if sid not in listed:
                    unlisted[sid] = name
                    continue
                if (problem := await check_item(client, game, sid, responses)) is not None:
                    bad.append(f"{sid} {listed[sid][1].name_key} ({listed[sid][0].name}): {problem}")
    assert unlisted == {}, ("served store items missing from store_catalog.SYSTEMS (add the system that hands them "
                            f"out, with its resolver and buy RPC): {unlisted}")
    assert bad == []
    assert {it.id for it in store_catalog.BY_NAME["exchanges"].items(game)} & seen  # the walk reached the exchanges


async def test_a_paid_store_item_without_contents_is_caught(client, game, monkeypatch):
    """The walk's purchase check bites: a store pack that rolls nothing takes its price for nothing."""
    responses = await serve(client)
    it = next(it for t in responses["store"].tabs for it in t.items
              if it.HasField("cost") and it.cost.count > 0 and store_catalog.owners(game, it.id) == ["store"])
    monkeypatch.setattr(inbox_store, "_roll_pack", lambda g, x, rng: [])
    assert await check_item(client, game, it.id, responses) == f"paid {it.cost.count} of {it.cost.item_id} and was given nothing"
