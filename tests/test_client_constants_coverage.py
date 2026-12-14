"""Every id the client's gamedata constants name for a server-fed feature is produced by the server, or sits on the one
exemption list with its reason.

The client reads constants.playerActivities / currencyIds / storeTabs / shipmentIds and looks the ids up in what the
server sends (the player's activities, inventory, store tabs and items, shipments). An id nothing serves leaves a
feature dead on screen with no error anywhere: the daily Arena Pack stayed locked on "NEXT IN:" for exactly that
reason (constants.playerActivities.dailyPvp was never sent). So each id must be:
- playerActivities: an activity the logged-in player is sent;
- currencyIds: an item some reward system grants (item_sources: the one list of every grant), a reward of an activity
  the player is sent, or the excess-token conversion's Token Shop tokens (inventory.py);
- storeTabs: a store tab id or a store item id the store serves (the group also names store items), asked while a
  Summoner Showdown season's store is open (its tab is served only then);
- shipmentIds: a shipment def id the shipments RPC serves.
"""

from __future__ import annotations

import pytest
from conftest import TEST_NOW

from arcane_server import inventory, item_sources
from arcane_server.app import GAME
from arcane_server.handlers import showdown_store
from arcane_server.proto import serverproto_pb2 as pb

GROUPS = ("playerActivities", "currencyIds", "storeTabs", "shipmentIds")

# "<group>.<name>" -> why the server does not produce it.
EXEMPT: dict[str, str] = {
    "currencyIds.friendHearts": "the v29 client never reads it",
    "shipmentIds.titans": "the v29 client never reads it",
    "currencyIds.social": "VIP Coins: only the HUD reads the id (a screen that enables that currency); the VIP "
                          "exchange is priced in gems / gold as the original's, and nothing known granted VIP Coins",
}

START = int(TEST_NOW.timestamp())
YEAR = 365 * 86400


def constant_ids(gd) -> dict[str, int]:
    """"<group>.<name>" -> id for every id the four groups hold (a list of {itemId} as <name>[i])."""
    c = gd.single("constants")
    out: dict[str, int] = {}
    for group in GROUPS:
        for name, v in (c.get(group) or {}).items():
            if isinstance(v, list):
                for i, x in enumerate(v):
                    out[f"{group}.{name}[{i}]"] = int(x["itemId"])
            elif v:
                out[f"{group}.{name}"] = int(v)
    return out


@pytest.fixture(autouse=True)
def _showdown_store_open(monkeypatch):
    """The game calendar one hour into the first Summoner Showdown round: its season's store (and tab) is open."""
    import time

    from arcane_server import clock
    from arcane_server.handlers import summoner_showdown as ss

    c = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c)
    clock.install(c)


async def produced(client) -> dict[str, set[int]]:
    game = client.http.app[GAME]
    game.player(client.public_id).level = 60  # every feature's level (the Showdown store: 30)
    game.save(client.public_id)
    player = (await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert showdown_store.sale(game, showdown_store._now()) is not None
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    shipments = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
    return {
        "playerActivities": {a.definition_id for a in player.activities},
        "currencyIds": {g.item for g in item_sources.grants(game, START, START + YEAR)}
                       | {r.id for a in player.activities for r in a.rewards} | {inventory.TOKEN_SHOP},
        "storeTabs": {t.id for t in store.tabs} | {it.id for t in store.tabs for it in t.items}
                     | {it.id for t in store.tabs for s in t.shelves for it in s.items},
        "shipmentIds": {s.def_id for s in shipments.shipments},
    }


async def test_every_client_constant_id_is_served_or_exempt(client):
    ids = constant_ids(client.http.app[GAME].gamedata)
    made = await produced(client)
    missing = [f"{key} = {i}" for key, i in ids.items()
               if i not in made[key.split(".")[0]] and key.split("[")[0] not in EXEMPT]
    assert not missing, (
        "the client reads these constants but the server never produces them (a feature stays dead on screen): "
        + ", ".join(missing) + ". Serve it (a player activity, a granted currency, a store tab / item, a shipment), "
        "or add it to EXEMPT in tests/test_client_constants_coverage.py with the reason.")


def test_exemptions_name_real_unserved_constants(server):
    ids = constant_ids(server.server.app[GAME].gamedata)
    assert set(EXEMPT) <= {k.split("[")[0] for k in ids}, "an EXEMPT entry names no constant: remove it"
