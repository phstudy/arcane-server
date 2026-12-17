"""A player's avatar is any item the client offers as one, and stays what the player chose. The client's avatar list
holds every owned talisman (achievement, limited and seasonal pass pins) and profile trophy; club avatars are the pins
alone. game.PLAYER_AVATAR_TYPES / CLUB_AVATAR_TYPES are those rules.

A trophy avatar was reset to the Day One talisman whenever the server restarted (the offline app: whenever the game
was closed), because the load-time fill (game.fill_missing_avatar) took only the two pin types as avatars. Every kind
is set, the server restarted over the same database, and the choice read back where the game shows it."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from client_model import avatar_drawn
from conftest import GameClient, require_client_data
from arcane_server import accounts, clock, inventory
from arcane_server import game as g
from arcane_server.app import GAME, create_app
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import clubs, friends, pvp
from arcane_server.proto import serverproto_pb2 as pb

ROOT = Path(__file__).resolve().parents[1]


def _item_types() -> list[str]:
    """gamedata InventoryItemType in declaration order (proto/gamedata.fbs)."""
    text = (ROOT / "proto/gamedata.fbs").read_text(encoding="utf-8")
    body = text.split("enum InventoryItemType:byte {", 1)[1].split("}", 1)[0]
    return [n.strip() for n in body.split(",") if n.strip()]


def _one_of_each(gd: Gamedata) -> dict[str, int]:
    """One gamedata item of every player avatar type that gamedata has (v29 has no SEASONAL_PASSPORT_PIN items)."""
    out: dict[str, int] = {}
    for iid, it in sorted(gd.by_id("inventoryItem").items()):
        if it.get("type") in g.PLAYER_AVATAR_TYPES and it.get("type") not in out:
            out[it["type"]] = iid
    return out


def test_avatar_types_are_the_clients():
    """The client's rules: player avatars are talismans and profile trophies, club avatars talismans only."""
    pins = {"ACHIEVEMENT_PIN", "LIMITED_PIN", "SEASONAL_PASSPORT_PIN"}
    assert g.CLUB_AVATAR_TYPES == pins
    assert g.PLAYER_AVATAR_TYPES == pins | {"PROFILE_TROPHY"}
    assert g.PLAYER_AVATAR_TYPES <= set(_item_types())


# --- the choice survives a restart, wherever it is shown --------------------------------------------------------


@pytest.fixture(scope="module")
def gd() -> Gamedata:
    require_client_data()
    return Gamedata(load_settings().gamedata_json)


def test_every_avatar_kind_has_items_and_icons(gd):
    kinds = _one_of_each(gd)
    assert set(kinds) == g.PLAYER_AVATAR_TYPES - {"SEASONAL_PASSPORT_PIN"}
    items = gd.by_id("inventoryItem")
    assert all(avatar_drawn(items, i) for i, it in items.items() if it.get("type") in g.PLAYER_AVATAR_TYPES)


@pytest.mark.parametrize("kind", sorted(g.PLAYER_AVATAR_TYPES - {"SEASONAL_PASSPORT_PIN"}))
async def test_chosen_avatar_survives_a_restart(aiohttp_client, settings, gd, kind):
    avatar = _one_of_each(gd)[kind]
    frame = next(i for i, it in sorted(gd.by_id("inventoryItem").items()) if it.get("type") == "PROFILE_FRAME")
    server = await aiohttp_client(create_app(settings))
    anon = "test-" + uuid.uuid4().hex
    c = await GameClient(server, anon).login()
    game = server.app[GAME]
    p = game.player(c.public_id)
    inventory.grant_item(p, avatar, 1)
    inventory.grant_item(p, frame, 1)
    game.save(c.public_id)
    await c.call("update_player_profile", pb.UpdatePlayerProfileRequest(new_avatar_id=avatar, new_frame_id=frame),
                 pb.UpdatePlayerProfileResponse)
    await c.ws.close()

    restarted = await aiohttp_client(create_app(settings))  # same database, a new server process (the game closed)
    c = await GameClient(restarted, anon).login()
    login = await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert (login.player.avatar_id, login.player.profile_frame_id) == (avatar, frame)
    own = await c.call("player_profile", pb.PlayerProfileRequest(), pb.PlayerProfileResponse)
    assert own.player.avatar_id == avatar
    game = restarted.server.app[GAME]
    stored = game.db.load_player(c.public_id)
    assert stored.avatar_id == avatar
    shown = {"friend row": friends.profile(game, c.public_id, clock.now()).avatar_id,
             "club member": clubs.member_profile(game, c.public_id).avatar_id,
             "pvp opponent": pvp.profile_simple(stored).avatar_id,
             "pvp opponent player": pvp.public_player(stored).avatar_id}
    assert shown == dict.fromkeys(shown, avatar)
    await c.ws.close()


async def test_avatar_not_offered_by_the_client_is_refused(client):
    game = client.http.server.app[GAME]
    p = game.player(client.public_id)
    skin = next(i for i, it in game.gamedata.by_id("inventoryItem").items() if it.get("type") == "UNIT_SKIN")
    trophy = _one_of_each(game.gamedata)["PROFILE_TROPHY"]
    inventory.grant_item(p, skin, 1)
    for bad in (skin, trophy):  # not an avatar; an avatar the player does not own
        res = await client.call_raw("update_player_profile", pb.UpdatePlayerProfileRequest(new_avatar_id=bad))
        assert res.response_code == pb.BAD_REQUEST
    assert p.avatar_id == g.DEFAULT_AVATAR


def test_imported_account_keeps_its_trophy_avatar(gd):
    """An imported account (accounts.complete_archived, run on import and on load) keeps a trophy avatar."""
    trophy = _one_of_each(gd)["PROFILE_TROPHY"]
    p = pb.Player(id="AVATAR01", username="x", level=50, avatar_id=trophy)
    p.item_inventory.add(id=trophy, count=1)
    accounts.complete_archived(gd, p)
    assert p.avatar_id == trophy
