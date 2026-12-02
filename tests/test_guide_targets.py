"""Guides (contextual message groups) whose steps need something the server supplies: a store tab a step deep-links
to, the stamp card panel a step points at. Modelled with the client's own decisions (tests/client_model.py) over
what the server actually sends."""

from __future__ import annotations

import pytest
from client_model import deep_linked_tab, stamps_available, stamps_view_shown
from conftest import CLIENT_VERSION

from arcane_server import tutorial
from arcane_server.app import GAME
from arcane_server.handlers import mystic_leap as ml
from arcane_server.handlers import sorcery_surge as ss
from arcane_server.handlers import stamps
from arcane_server.proto import serverproto_pb2 as pb

STAMP_GUIDE = 865823638418325  # Home "exciting new feature" -> Gems tab -> the card's "i"


def gd(client):
    return client.http.app[GAME].gamedata


def group(client, gid: int) -> dict:
    return next(g for g in tutorial.groups(gd(client)) if int(g["id"]) == gid)


def can_unlock(g: dict) -> bool:
    """The server unlocks the group at some point: no requirement (at once) or one it evaluates, not NeverUnlock."""
    name = g.get("unlockRequirement") or ""
    return not name or (name != "NeverUnlock" and tutorial.implemented(name))


async def served_kill_switch(client, tmp_path) -> bool:
    meta = await client.http.post("/meta", data=pb.RequestEnvelope(
        client_version=CLIENT_VERSION, payload=pb.MetadataRequest().SerializeToString()).SerializeToString())
    version = pb.MetadataResponse.FromString(pb.ResponseEnvelope.FromString(await meta.read()).payload).gamedata_version
    (tmp_path / "g.bin").write_bytes(await (await client.http.get(f"/gamedata/{version}/gamedata-static.bin")).read())
    return stamps._read(str(tmp_path / "g.bin")).kill_switch


@pytest.fixture
def every_tab(client, monkeypatch):
    """A player for whom the store has every tab the server makes: level 70, Mystic Leap on sale, Sorcery Surge."""
    on_sale = ml.sale_window(2025, ml.SALES[0])[0] + 3600
    monkeypatch.setattr(ml, "_now", lambda: on_sale)
    monkeypatch.setattr(ss, "_now", lambda: 1_800_000_000)
    client.http.app[GAME].player(client.public_id).level = 70


async def test_stamp_guide_reaches_the_card_it_points_at(client, tmp_path, every_tab):
    """Step 0 (Home, STAMPS_AVAILABLE) deep-links to the Gems tab; step 1 points at StampsView's StampsInfoButton (the
    card panel's "i" at the top of the store; tapping it opens the card's info and ends the guide)."""
    g = group(client, STAMP_GUIDE)
    assert can_unlock(g) and g["displayConditionType"] == "STAMPS_AVAILABLE"
    first, second = g["messages"]
    kill = await served_kill_switch(client, tmp_path)
    status = (await client.call("stamp_status", pb.StampStatuRequest(), pb.StampStatusResponse)).stamp_progress
    assert stamps_available(kill, status)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert first["deepLinkLocation"] == "STORE_TAB" and deep_linked_tab(store, first["deepLinkSublocation"])
    assert (second["type"], second["viewTriggers"], second["pointAtId"]) == ("POINT_AT", ["StampsView"],
                                                                             "StampsInfoButton")
    set_ids = {int(s["id"]) for s in gd(client).table("stampSet")}
    assert stamps_view_shown(kill, status, set_ids)


async def test_every_guide_store_link_names_a_served_tab(client, every_tab):
    """Each guide the server can unlock that deep-links to a store tab finds that tab in the store it serves (the
    Mystic Leap guide's tab had an id of our own, so the guide opened the store on another tab)."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    links = [(int(g["id"]), m["deepLinkSublocation"]) for g in tutorial.groups(gd(client)) if can_unlock(g)
             for m in g["messages"] if m.get("deepLinkLocation") == "STORE_TAB"]
    assert links  # the stamp, Mystic Leap and Sorcery Surge guides
    assert [(gid, tab) for gid, tab in links if deep_linked_tab(store, tab) is None] == []


def test_store_item_pointers_name_items_the_server_sells(server):
    """A guide step pointing at a store item's buy button ("<item>:*buy_button") needs that item in the store; the
    one whose item the server does not sell (Tutorial_GrandGacha's 8016472464537270) must never unlock."""
    game = server.server.app[GAME]
    sold = {tutorial.TUTORIAL_PACK_ID}
    for g in tutorial.groups(game.gamedata):
        for m in g["messages"]:
            target = (m.get("pointAtId") or "").split(":")[0]
            if m.get("pointAtId", "").endswith("*buy_button") and int(target) not in sold:
                assert not can_unlock(g), (g["id"], m["pointAtId"])
