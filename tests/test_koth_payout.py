"""The tournament's daily reward reaches a player who plays once a day, whatever payout hour they chose
(Discord report 2026-12-26: rewards came rarely, then several at once, and never with the hour set to the daily reset)."""

from __future__ import annotations

import dataclasses
import time
import types
import uuid
from datetime import datetime

import pytest
from client_model import koth_day_ended
from conftest import GameClient

from arcane_server import clock
from arcane_server.app import GAME, create_app
from arcane_server.proto import serverproto_pb2 as pb

DAY = 86400
NOON = int(datetime(2023, 12, 7, 12, tzinfo=clock.zone("UTC")).timestamp())


@pytest.fixture
def advance(monkeypatch):
    """The server's clock stands still and moves only by advance(seconds)."""
    t = [float(int(time.time()))]
    monkeypatch.setattr(clock, "time", types.SimpleNamespace(time=lambda: t[0]))

    def move(seconds: int) -> None:
        t[0] += seconds

    return move


async def visit(aiohttp_client, settings, speed: int, anon_id: str):
    """The app opened: its server starts, the player logs in, the client asks for the payout if it thinks it is due."""
    s = dataclasses.replace(settings, game_epoch=NOON, toggles=dataclasses.replace(settings.toggles, game_speed=speed))
    c = await GameClient(await aiohttp_client(create_app(s)), anon_id).login()
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    if koth_day_ended(p, int(clock.time.time())):
        await c.call("koth_send_payout", pb.KothSendPayoutRequest(), pb.KothSendPayoutResponse)
    return c


async def rewards(c) -> int:
    inbox = await c.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    return sum(m.subject_key == "KOTH_INBOXMESSAGE_SHARED_SUBJECT" for m in inbox.messages)


@pytest.mark.parametrize("speed", [1, 7])
@pytest.mark.parametrize("hour", [0, 24, 8, 13])  # 0: never changed (9 pm); 24: midnight, with the daily reset
async def test_one_visit_a_day_gets_one_reward_a_day(aiohttp_client, settings, advance, hour, speed):
    c = await visit(aiohttp_client, settings, speed, "test-" + uuid.uuid4().hex)
    if hour:
        await c.call("update_player_time_settings", pb.UpdatePlayerTimeSettingsRequest(koth_payout_custom_time_offset=hour),
                     pb.UpdatePlayerTimeSettingsResponse)
    got = []
    for _ in range(3):
        await c.ws.close()
        advance(-(-DAY // speed))  # the next game day, the same hour
        c = await visit(aiohttp_client, settings, speed, c.anon_id)
        got.append(await rewards(c))
    assert got == [1, 2, 3]
    await c.ws.close()


async def test_a_payout_time_far_ahead_comes_back_to_the_next_one(aiohttp_client, settings, advance):
    """An account brought in from another calendar can carry a payout time months ahead: the client would never ask."""
    c = await visit(aiohttp_client, settings, 1, "test-" + uuid.uuid4().hex)
    game = c.http.app[GAME]
    game.player(c.public_id).koth_payout_timestamp = clock.now() + 90 * DAY
    game.save(c.public_id)
    got = []
    for _ in range(2):
        await c.ws.close()
        advance(DAY)
        c = await visit(aiohttp_client, settings, 1, c.anon_id)
        got.append(await rewards(c))
    assert got[1] >= 1
    await c.ws.close()
