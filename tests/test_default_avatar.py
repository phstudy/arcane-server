"""Every player shows an avatar where the client draws one (friend rows, club rosters, opponents): the client draws
nothing for avatar 0 (tests/client_model.avatar_drawn). A new account starts with the Day One talisman and owns it,
an account stored with avatar 0 gets it when it loads, and a player who states none (a roster-only club member) is
shown with it, as is every imported account (tests/test_archived_completion.py)."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from client_model import avatar_drawn
from conftest import GameClient
from arcane_server import clock
from arcane_server import game as g
from arcane_server.app import GAME
from arcane_server.app import create_app
from arcane_server.handlers import clubs, friends, pvp
from arcane_server.proto import serverproto_pb2 as pb


def _owns(p: pb.Player, item: int) -> bool:
    return any(i.id == item and i.count > 0 for i in p.item_inventory)


@pytest.mark.parametrize("skip_tutorial", [False, True], ids=["tutorial", "tutorial_skipped"])
async def test_new_account_has_an_avatar_on_its_friend_row(aiohttp_client, settings, skip_tutorial):
    s = dataclasses.replace(settings, toggles=dataclasses.replace(settings.toggles, skip_tutorial=skip_tutorial))
    server = await aiohttp_client(create_app(s))
    game = server.app[GAME]
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    p = game.player(c.public_id)
    assert p.avatar_id == g.DEFAULT_AVATAR and _owns(p, g.DEFAULT_AVATAR)
    items = game.gamedata.by_id("inventoryItem")
    row = friends.profile(game, c.public_id, clock.now())  # what another player's friend list shows
    assert avatar_drawn(items, row.avatar_id)
    await c.ws.close()


async def test_stored_account_without_avatar_gets_it_on_load(server):
    game = server.app[GAME]
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    await c.ws.close()
    p = game.player(c.public_id)
    p.avatar_id = 0
    del p.item_inventory[:]
    game.db.save_player(p)  # as an account made before new accounts got one
    blob = game.db.load_player_blob(c.public_id)
    game.db.mark_conformed(c.public_id, game.conform_key, blob)
    game._players.pop(c.public_id)
    loaded = game.loaded(c.public_id)
    assert loaded.avatar_id == g.DEFAULT_AVATAR and _owns(loaded, g.DEFAULT_AVATAR)
    assert game.db.load_player(c.public_id).avatar_id == g.DEFAULT_AVATAR  # saved: profiles read the stored account


async def test_players_who_state_no_avatar_are_shown_with_the_default(server):
    """A player known only by id (a roster-only club member, no account) as a friend, a club member and an opponent."""
    game = server.app[GAME]
    items = game.gamedata.by_id("inventoryItem")
    p = pb.Player(id="0000F00D", username="roster", level=40)
    assert not game.has_player(p.id)
    shown = [friends.profile(game, p.id, clock.now()).avatar_id, clubs.member_profile(game, p.id).avatar_id,
             pvp.profile_simple(p).avatar_id, pvp.public_player(p).avatar_id]
    assert all(avatar_drawn(items, a) for a in shown)
