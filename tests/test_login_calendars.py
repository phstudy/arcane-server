"""The limited-time login calendars (handlers/login_calendars.py), played the way the v29 client does it:
the player sees a preview tab (player.daily_rewards, is_preview), taps BUY / FREE, which opens the calendar in the store
(store_item_def), takes it there (buy_store_item -> daily_reward_id), then claims one day a day (claim_daily_reward)."""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest
from client_model import claimable_daily_reward, home_opens_daily_login, store_bottom_label, store_preview_label

from arcane_server import schedule
from arcane_server.handlers import login_calendars as lc
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

DAY = 86400
GEMS = 31
HAUNTED = next(c for c in lc.CALENDARS if c.key == "haunted")  # free, 2023-10-08 for 7 days
PIXAR = next(c for c in lc.CALENDARS if c.key == "pixar_fest")  # sold, 2023-09-19 for 7 days


def at(y: int, m: int, d: int, hour: int = 12) -> int:
    return int(datetime(y, m, d, hour, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


@pytest.fixture
def clock(monkeypatch):
    """The server's wall clock (game time = real time in tests). Listed before `client`: the account logs in then."""
    now = {"t": at(2023, 10, 9)}
    monkeypatch.setattr(time, "time", lambda: float(now["t"]))
    return now


def _level_up(game, client, level: int = 20) -> pb.Player:
    p = game.player(client.public_id)
    p.level = level  # the Haunted calendar needs level 15, the calendar tabs level 4
    return p


async def _player(client) -> pb.Player:
    return (await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player


def _entry(p: pb.Player, reward_id: int) -> pb.DailyReward | None:
    return next((r for r in p.daily_rewards if r.reward_id == reward_id), None)


def _client_shows_tab(p: pb.Player, reward_id: int, now: int) -> bool:
    """The client's login-reward tabs: completed entries get no tab, previews only while still on offer."""
    e = _entry(p, reward_id)
    return e is not None and not e.completed and (not e.is_preview or e.store_item_available_time > now)


async def _store_item(client, store_item_id: int) -> pb.StoreItem | None:
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    return next((it for t in store.tabs for it in t.items if it.id == store_item_id), None)


async def _claim(client, reward_id: int, index: int) -> pb.ResponseEnvelope:
    return await client.call_raw("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=reward_id, reward_index=index))


async def test_free_calendar_preview_take_and_claim_day_by_day(clock, client, game):
    _level_up(game, client)
    rewards = game.gamedata.by_id("dailyReward")[HAUNTED.reward_id]["tiers"][0]["rewards"]
    p = await _player(client)
    e = _entry(p, HAUNTED.reward_id)
    assert e is not None and e.is_preview and _client_shows_tab(p, HAUNTED.reward_id, clock["t"])
    assert e.store_item_def == HAUNTED.store_item_id and e.store_item_cost_count == 0  # FREE button
    sale_end = e.store_item_available_time
    assert sale_end > clock["t"]
    # not taken yet: nothing to claim
    assert (await _claim(client, HAUNTED.reward_id, 0)).response_code == pb.BAD_REQUEST

    # the FREE button opens the store at the calendar: it is there, free, once
    item = await _store_item(client, HAUNTED.store_item_id)
    assert item is not None and item.is_free and item.daily_reward_id == HAUNTED.reward_id
    assert item.store_pack_type == lc.PACK_TYPE and item.purchase_limits.purchase_data[0].count == 0
    bought = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=HAUNTED.store_item_id),
                               pb.BuyStoreItemResponse)
    assert bought.daily_reward_id == HAUNTED.reward_id and not bought.inventory_delta.items
    # taken: the card leaves the store (its days are claimed in the daily login popup). Kept as OUT OF STOCK, its FREE
    # button would stay (the client disables it only on a cooldown) and every tap would be refused.
    assert await _store_item(client, HAUNTED.store_item_id) is None
    assert not any(it.id == HAUNTED.store_item_id for t in bought.refreshed_store.tabs for it in t.items)
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=HAUNTED.store_item_id))
    assert again.response_code == pb.BAD_REQUEST
    p = await _player(client)
    e = _entry(p, HAUNTED.reward_id)
    assert not e.is_preview and e.reward_index == 0 and _client_shows_tab(p, HAUNTED.reward_id, clock["t"])

    # day 1 now, then refused until tomorrow
    res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=HAUNTED.reward_id),
                            pb.DailyRewardClaimResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(rewards[0]["itemId"], rewards[0]["count"])]
    assert res.daily_reward.reward_index == 1 and not res.daily_reward.is_preview
    assert (await _claim(client, HAUNTED.reward_id, 1)).response_code == pb.BAD_REQUEST
    clock["t"] += DAY
    res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=HAUNTED.reward_id, reward_index=1),
                            pb.DailyRewardClaimResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(rewards[1]["itemId"], rewards[1]["count"])]

    # a missed day only delays: after the sale it is still claimed to its end, then its tab is gone
    clock["t"] = sale_end + 3 * DAY
    for i in range(2, len(rewards)):
        await _player(client)
        res = await client.call("claim_daily_reward",
                                pb.DailyRewardClaimRequest(reward_id=HAUNTED.reward_id, reward_index=i),
                                pb.DailyRewardClaimResponse)
        clock["t"] += DAY
    assert res.daily_reward.completed
    p = await _player(client)
    assert not _client_shows_tab(p, HAUNTED.reward_id, clock["t"])
    assert await _store_item(client, HAUNTED.store_item_id) is None  # the sale is over


async def _home(client, now: int) -> bool:
    """Back to HOME after today's monthly check-in: does the client open the daily login popup?"""
    await client.call_raw("claim_daily_login", pb.ClaimDailyLoginRequest())
    return home_opens_daily_login(await _player(client), now)


async def test_finished_calendar_never_opens_the_popup_again(clock, client, game):
    """The popup opens on HOME while a taken calendar has a day to claim, never once it is finished: the client counts
    any taken entry whose reset_time has passed as claimable, completed or not (it opened on every HOME from the day
    after the last claim on, Discord report 2026-12-07)."""
    _level_up(game, client)
    rewards = game.gamedata.by_id("dailyReward")[HAUNTED.reward_id]["tiers"][0]["rewards"]
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=HAUNTED.store_item_id),
                      pb.BuyStoreItemResponse)
    for i in range(len(rewards)):
        p = await _player(client)
        assert claimable_daily_reward(p, clock["t"]).reward_id == HAUNTED.reward_id  # today's day: the popup opens
        res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=HAUNTED.reward_id,
                                                                                 reward_index=i),
                                pb.DailyRewardClaimResponse)
        assert not await _home(client, clock["t"])
        clock["t"] += DAY + 60  # the next day's claim opens once reset_time (claim + 24 h) has passed
    assert res.daily_reward.completed
    for later in (0, DAY, 30 * DAY, at(2024, 10, 1) - clock["t"]):  # until it is offered again the next year
        assert claimable_daily_reward(pb.Player(daily_rewards=[res.daily_reward]), clock["t"] + later) is None
        clock["t"] += later
        assert not await _home(client, clock["t"])


async def test_finished_calendar_saved_before_the_fix_stops_opening_the_popup(clock, client, game):
    """A calendar finished on an earlier server version kept its last claim's reset_time: the next player load
    clears it."""
    _level_up(game, client)
    await _player(client)  # the preview of this sale
    e = _entry(game.player(client.public_id), HAUNTED.reward_id)
    e.is_preview, e.completed, e.reward_index, e.reset_time = False, True, 7, clock["t"] - DAY
    assert claimable_daily_reward(pb.Player(daily_rewards=[e]), clock["t"]) is not None
    assert not await _home(client, clock["t"])


async def test_untaken_preview_goes_away_after_the_sale_and_comes_back_next_year(clock, client, game):
    _level_up(game, client)
    p = await _player(client)
    assert _entry(p, HAUNTED.reward_id).is_preview
    clock["t"] = at(2023, 10, 20)
    p = await _player(client)
    assert _entry(p, HAUNTED.reward_id) is None
    assert (await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=HAUNTED.store_item_id))
            ).response_code == pb.BAD_REQUEST
    clock["t"] = at(2024, 10, 9)
    p = await _player(client)
    assert _entry(p, HAUNTED.reward_id).is_preview


async def test_too_low_level_sees_no_calendar(clock, client, game):
    _level_up(game, client, level=10)  # Haunted: PlayerLevelGreaterThanOrEqualTo15
    p = await _player(client)
    assert _entry(p, HAUNTED.reward_id) is None
    assert await _store_item(client, HAUNTED.store_item_id) is None


async def test_sold_calendar_costs_gems(clock, client, game):
    clock["t"] = at(2023, 9, 20)
    p = _level_up(game, client)
    grant_item(p, GEMS, 5000)
    p = await _player(client)
    e = _entry(p, PIXAR.reward_id)
    assert e.is_preview and (e.store_item_cost_item_id, e.store_item_cost_count) == (GEMS, PIXAR.price)
    item = await _store_item(client, PIXAR.store_item_id)
    assert not item.is_free and (item.cost.item_id, item.cost.count) == (GEMS, PIXAR.price)
    gems = item_count(game.player(client.public_id), GEMS)
    res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=PIXAR.store_item_id),
                            pb.BuyStoreItemResponse)
    assert res.daily_reward_id == PIXAR.reward_id
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(GEMS, -PIXAR.price)]
    assert item_count(game.player(client.public_id), GEMS) == gems - PIXAR.price
    await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=PIXAR.reward_id),
                      pb.DailyRewardClaimResponse)


async def test_previews_get_new_badges(clock, client, game):
    """SpecialOfferDynamicMessage.available_daily_reward_ids lists the calendars on offer (the client badges them)."""
    _level_up(game, client)
    env = await client.call_raw("player", pb.PlayerRequest())  # a connection's first response carries the offers
    msgs = [pb.SpecialOfferDynamicMessage.FromString(d.payload) for d in env.dynamic_messages
            if d.type == pb.SPECIAL_OFFER_UPDATED_DYNAMIC_MESSAGE]
    assert msgs and HAUNTED.reward_id in msgs[-1].available_daily_reward_ids


async def test_news_lists_the_calendars(clock, client, game):
    its = [it for it in schedule.items(game, at(2023, 1, 1), at(2024, 1, 1)) if it.kind == "login_calendar"]
    assert {it.key.split(":")[1] for it in its} == {c.key for c in lc.CALENDARS}
    haunted = next(it for it in its if HAUNTED.key in it.key)
    assert haunted.end - haunted.begin == lc.SALE_DAYS * DAY and haunted.link_sub == str(HAUNTED.store_item_id)
    assert schedule.KINDS["login_calendar"].link == "Store"


def test_every_calendar_resolves(server):
    from arcane_server.app import GAME

    assert lc.content_problems(server.server.app[GAME]) == []


async def _inbox(client) -> list[pb.InboxMessage]:
    return list((await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)).messages)


ANNIVERSARY = next(c for c in lc.CALENDARS if c.key == "anniversary_y4_aladdin")  # 2024-03-08, 24 days


async def test_anniversary_calendar_is_announced_by_its_mail_while_on_sale(clock, client, game):
    """The 4-year anniversary calendar's own mail (content/client_keys.json anniversary_calendar_mail_*) arrives once
    when its sale is on and leaves with the sale."""
    clock["t"] = at(2025, 3, 9)
    _level_up(game, client)
    mails = [m for m in await _inbox(client) if m.id.startswith("login_calendar:anniversary_y4_aladdin:")]
    assert [(m.subject_key, m.body_key) for m in mails] == [ANNIVERSARY.mail]
    sale = lc.active(at(2025, 3, 9))[0]
    assert sale.calendar is ANNIVERSARY and mails[0].expiry_timestamp == sale.end
    # "Claim before March 31": on sale 3/8 - 3/30 (Pacific)
    assert datetime.fromtimestamp(sale.end, lc.zone(lc.TZ)).strftime("%m-%d %H") == "03-31 00"
    assert len([m for m in await _inbox(client) if m.id == mails[0].id]) == 1  # once
    clock["t"] = at(2025, 4, 2)
    assert not [m for m in await _inbox(client) if m.id.startswith("login_calendar:anniversary_y4_aladdin:")]


async def test_no_calendar_mail_below_the_calendars_level(clock, client, game):
    _level_up(game, client, level=10)  # Haunted: level 15
    assert not [m for m in await _inbox(client) if m.id.startswith("login_calendar:haunted:")]
    _level_up(game, client, level=20)
    assert [m.subject_key for m in await _inbox(client) if m.id.startswith("login_calendar:haunted:")] == [
        "INBOX_EVENT_202210_HAUNTED_CALENDAR_SUBJECT"]


def test_every_calendar_mail_text_exists(server):
    from arcane_server.app import GAME
    from arcane_server.handlers import feature_mail

    game = server.server.app[GAME]
    assert [k for k in feature_mail.declared(game) if k[0] == "login_calendar"]
    assert not [p for p in feature_mail.content_problems(game) if p.startswith("login_calendar")]


def test_every_calendar_card_shows_what_its_days_give(server):
    """The store card's previews: under each highlighted item the client prints its range in item_counts; a calendar
    gives every day's reward, so each item shows its total over the calendar, guaranteed (no CHANCE tag). An item
    missing from item_counts printed "18,446,744,073,709,551,615 - 0"."""
    from arcane_server.app import GAME

    gd = server.app[GAME].gamedata
    for c in lc.CALENDARS:
        it = lc.store_item(gd, lc._sale(c, 2023))
        totals: dict[int, int] = {}
        for r in gd.by_id("dailyReward")[c.reward_id]["tiers"][0]["rewards"]:
            totals[int(r["itemId"])] = totals.get(int(r["itemId"]), 0) + int(r["count"])
        assert it.highlighted_items and set(it.highlighted_items) == set(totals), c.key
        assert {x: store_preview_label(it, x) for x in it.highlighted_items} == {x: f"{n:,}" for x, n in totals.items()}
        assert all(x.guaranteed for x in it.item_counts), c.key
        assert store_bottom_label(it) == "1 / 1 AVAILABLE", c.key


def test_a_card_that_highlights_an_unlisted_item_fails_the_startup_check(server, monkeypatch):
    from arcane_server.app import GAME
    from arcane_server.handlers import inbox_store

    real = lc.store_item

    def without_counts(gd, s):
        it = real(gd, s)
        del it.item_counts[:]
        return it

    monkeypatch.setattr(lc, "store_item", without_counts)
    problems = lc.content_problems(server.app[GAME])
    assert any("is not in item_counts" in m for m in problems)
    assert inbox_store.unlisted_highlights(pb.StoreItem(id=1, highlighted_items=[5], item_counts=[
        pb.ItemCountRange(item_id=5, count_min=1, count_max=1)])) == []
