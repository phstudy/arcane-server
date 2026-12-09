"""The limited-time login calendars (handlers/login_calendars.py), played the way the v29 client does it:
the player sees a preview tab (player.daily_rewards, is_preview), taps BUY / FREE, which opens the calendar in the store
(store_item_def), takes it there (buy_store_item -> daily_reward_id), then claims one day a day (claim_daily_reward)."""

from __future__ import annotations

import json
import struct
import time
from datetime import datetime, timezone

import pytest
from client_model import claimable_daily_reward, home_opens_daily_login, store_bottom_label, store_preview_label

from arcane_server import schedule
from arcane_server.gamedata import REWARD_ITEM_REPLACEMENTS
from arcane_server.handlers.passport import catalog as passport_catalog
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
    assert {it.key.split(":")[1] for it in its} == {c.key for c in lc.CALENDARS if not c.evergreen}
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
    sale = next(s for s in lc.active(at(2025, 3, 9)) if not s.calendar.evergreen)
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
        assert store_bottom_label(it) == f"{c.limit} / {c.limit} AVAILABLE", c.key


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


OUTFIT_CALENDARS = {  # key: (first day, outfit token); the original's free outfit calendars of 2021-23
    "anniversary_y1_hades": ((3, 21), 161988159679003),
    "anniversary_y2_merida": ((3, 24), 1706072622560520),
    "anniversary_y3_syndrome": ((3, 25), 7010875925351183),
    "calhoun_wedding": ((6, 17), 1463305566066865),
    "stitch_anniversary_cobra": ((6, 21), 1016986121328974),
    "shark_maui": ((7, 10), 130190567838733),
    "bermuda_merlin": ((7, 15), 246048371277276),
    "winter_vacation_genie": ((12, 1), 6623514956389172),
}


@pytest.mark.parametrize("key", sorted(OUTFIT_CALENDARS))
async def test_outfit_calendar_is_free_on_its_day_and_unlocks_its_outfit(clock, client, game, key):
    """Each free outfit calendar is offered every year from the original's day; taken and claimed to its end, it gives
    the 100 tokens that unlock its outfit."""
    (month, day), token = OUTFIT_CALENDARS[key]
    c = next(c for c in lc.CALENDARS if c.key == key)
    assert (c.month, c.day, c.usd) == (month, day, 0.0)
    clock["t"] = at(2025, month, day, 20)  # the sale starts at midnight Pacific
    _level_up(game, client)
    p = await _player(client)
    assert _entry(p, c.reward_id).is_preview and _client_shows_tab(p, c.reward_id, clock["t"])
    item = await _store_item(client, c.store_item_id)
    assert item is not None and item.is_free
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=c.store_item_id), pb.BuyStoreItemResponse)
    days = len(game.gamedata.by_id("dailyReward")[c.reward_id]["tiers"][0]["rewards"])
    for i in range(days):
        await _player(client)
        await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=c.reward_id, reward_index=i),
                          pb.DailyRewardClaimResponse)
        clock["t"] += DAY
    assert item_count(game.player(client.public_id), token) == 100
    clock["t"] = at(2025, month, day, 20) - 2 * DAY
    assert c not in [s.calendar for s in lc.active(clock["t"])]


LEGACY_MISTLETOKENS, MISTLETOKENS = 7260808292467772, 3774104913733131  # gamedata.REWARD_ITEM_REPLACEMENTS


async def test_winter_calendar_pays_the_mistletokens_the_winter_festival_takes(clock, client, game):
    """The Vacation Genie calendar's row names the 2021 Mistletokens, which nothing here spends; its days pay the
    winter festival's coin (same name and picture) instead."""
    from arcane_server.handlers import festivals

    winter = next(f for f in festivals.FESTIVALS if f.key == "winter")
    assert winter.coin == MISTLETOKENS
    # no reward anywhere still pays the legacy item (only its own inventoryItem row names it)
    assert [t for t, v in game.gamedata.raw.items() if t != "inventoryItem" and str(LEGACY_MISTLETOKENS) in json.dumps(v)] == []
    c = next(c for c in lc.CALENDARS if c.key == "winter_vacation_genie")
    clock["t"] = at(2025, 12, 1, 20)
    _level_up(game, client)
    await _player(client)
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=c.store_item_id), pb.BuyStoreItemResponse)
    res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=c.reward_id, reward_index=0),
                            pb.DailyRewardClaimResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(MISTLETOKENS, 2500)]
    p = game.player(client.public_id)
    assert item_count(p, MISTLETOKENS) == 2500 and item_count(p, LEGACY_MISTLETOKENS) == 0


def _served_rewards(buf: bytes, table: str, row_id: int) -> list[int]:
    """Every ItemCount itemId under the `table` row `row_id` of a gamedata .bin."""
    from arcane_server import flatbuf

    root_field = flatbuf.field(buf, flatbuf.root(buf), flatbuf.field_index("StaticGamedata", table))
    schema = "DailyReward" if table == "dailyReward" else "PassportSeason"
    row = next(p for p in flatbuf.vector_tables(buf, root_field)
               if struct.unpack_from("<Q", buf, flatbuf.field(buf, p, flatbuf.field_index(schema, "id")))[0] == row_id)
    ids, stack = [], [(schema, row)]
    while stack:
        t, pos = stack.pop()
        for i, (_, ft) in enumerate(flatbuf.schema_types(t)):
            sub, f = ft.strip("[]"), flatbuf.field(buf, pos, i)
            if f is None or sub not in flatbuf.schema_tables():
                continue
            for p in (flatbuf.vector_tables(buf, f) if ft.startswith("[") else [flatbuf.deref(buf, f)]):
                if sub == "ItemCount":
                    ids.append(struct.unpack_from("<Q", buf, flatbuf.field(buf, p, 0))[0])
                else:
                    stack.append((sub, p))
    return sorted(ids)


@pytest.mark.parametrize("table, row_id", [("dailyReward", 1338295903486363), ("passportSeason", 947793371517357)])
def test_served_gamedata_names_the_mistletokens_the_server_pays(game, table, row_id):
    """The client draws these rewards from its own gamedata: the served .bin names what the server pays."""
    from arcane_server import served_gamedata

    original = _served_rewards(passport_catalog(game).gamedata, table, row_id)
    assert LEGACY_MISTLETOKENS in original  # the row this is about
    served = _served_rewards(served_gamedata.served_gamedata(game, "http://test").data, table, row_id)
    assert LEGACY_MISTLETOKENS not in served and served == sorted(
        REWARD_ITEM_REPLACEMENTS.get(i, i) for i in original)
    server_side = json.dumps(game.gamedata.by_id(table)[row_id])
    assert str(LEGACY_MISTLETOKENS) not in server_side and str(MISTLETOKENS) in server_side


EVERGREEN = {c.key: c for c in lc.CALENDARS if c.evergreen}


def test_the_undated_paid_calendars_and_their_prices():
    """The undated paid calendars are always on sale: the four of the 2021-05 store at their prices, the other three at
    the estimated ones (gems: the dollars rounded x 100)."""
    assert {k: c.usd for k, c in EVERGREEN.items()} == {
        "gold": 3.99, "energy": 2.99, "ultimate_chest": 4.99, "gems": 3.99,
        "ascension_energy": 7.99, "inferno_energy": 12.99, "ability_runes": 5.99}
    assert EVERGREEN["inferno_energy"].price == 1300 and EVERGREEN["gold"].price == 400
    for t in (at(2024, 2, 29), at(2026, 7, 1, 7), at(2027, 12, 31, 23)):
        assert {s.calendar.key for s in lc.active(t) if s.calendar.evergreen} == set(EVERGREEN)


async def _buy(client, c) -> pb.ResponseEnvelope:
    return await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=c.store_item_id))


async def test_a_paid_calendar_runs_again_up_to_three_times_a_month(clock, client, game):
    """GOLD LOGIN CALENDAR: bought, it leaves the store while its 7 days run; done, it is back ("2 / 3 AVAILABLE")
    and can be bought again; after the third run of the month it stays out until the next month ("3 / 3")."""
    gold = EVERGREEN["gold"]
    rewards = game.gamedata.by_id("dailyReward")[gold.reward_id]["tiers"][0]["rewards"]
    clock["t"] = at(2026, 5, 1, 9)
    p = _level_up(game, client)
    grant_item(p, GEMS, 5000)
    for run in range(3):
        item = await _store_item(client, gold.store_item_id)
        assert store_bottom_label(item) == f"{3 - run} / 3 AVAILABLE" and item.cost.count == gold.price
        assert (await _buy(client, gold)).response_code == pb.OK
        assert await _store_item(client, gold.store_item_id) is None  # running
        assert (await _buy(client, gold)).response_code == pb.BAD_REQUEST
        got = 0
        for d in range(len(rewards)):
            res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=gold.reward_id, reward_index=d),
                                    pb.DailyRewardClaimResponse)
            got += sum(i.count for i in res.inventory_delta.items if i.id == 13)
            clock["t"] += DAY
        assert got == sum(int(r["count"]) for r in rewards) == 1_800_000
        assert _entry(await _player(client), gold.reward_id).completed or run < 2
    assert await _store_item(client, gold.store_item_id) is None  # third run done: none left in May
    assert (await _buy(client, gold)).response_code == pb.BAD_REQUEST
    clock["t"] = at(2026, 6, 1, 9)
    assert store_bottom_label(await _store_item(client, gold.store_item_id)) == "3 / 3 AVAILABLE"


@pytest.mark.parametrize("key, month", [("free_gems_25", 2), ("free_energy_25", 4), ("free_runes_25", 5),
                                        ("free_ultimate_25", 8)])
async def test_a_free_25_day_calendar_once_a_year(clock, client, game, key, month):
    """The four free 25-day calendars: one a year on the first of its month, from level 7 (the row's requirement),
    free, its 25 days all claimed."""
    c = next(c for c in lc.CALENDARS if c.key == key)
    rewards = game.gamedata.by_id("dailyReward")[c.reward_id]["tiers"][0]["rewards"]
    assert len(rewards) == 25 and not c.usd and not c.evergreen
    clock["t"] = at(2026, month, 1, 9)
    _level_up(game, client, level=6)
    assert await _store_item(client, c.store_item_id) is None
    _level_up(game, client, level=7)
    item = await _store_item(client, c.store_item_id)
    assert item.is_free and item.subtitle_key.startswith("LOGIN_D30_")
    assert (await _buy(client, c)).response_code == pb.OK
    got: dict[int, int] = {}
    for d in range(25):
        res = await client.call("claim_daily_reward", pb.DailyRewardClaimRequest(reward_id=c.reward_id, reward_index=d),
                                pb.DailyRewardClaimResponse)
        for i in res.inventory_delta.items:
            got[i.id] = got.get(i.id, 0) + i.count
        clock["t"] += DAY
    want: dict[int, int] = {}
    for r in rewards:
        want[int(r["itemId"])] = want.get(int(r["itemId"]), 0) + int(r["count"])
    assert {i: n for i, n in got.items() if i in want} == want
    clock["t"] = at(2026, month, 10)
    assert await _store_item(client, c.store_item_id) is None  # its 7-day sale is over
