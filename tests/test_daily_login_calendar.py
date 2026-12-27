"""The daily login calendar's missed days ("+", 50-gem buy-back) agree with the server's buy_expired_daily_login.

The client draws every slot from the player we send (matches the v29 client): slot `index` shows the state of
calendar day index + 1; the green "+" shows
for ExpiredCanBuy and ExpiredCannotBuyYet, the BUY button is enabled only for ExpiredCanBuy. The state of calendar day d:
- d == starting_day_today: today's slot (CanClaim / bonus / Claimed, tests/test_daily_login_badge.py);
- d <= days_claimed_this_month: Claimed;
- d > current_calendar_date.day: FutureDay;
- otherwise missed: ExpiredCanBuy if d == days_claimed_this_month + 1, else ExpiredCannotBuyYet.
An account created mid-month (the phone of 2026-11-18) is drawn the same way: its first claim is day 1's reward and
the days from the 2nd to today show "+", bought back one at a time from the earliest; the server agrees.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone

import pytest
from client_model import home_opens_daily_login

from arcane_server.handlers import home as home_mod
from arcane_server.inventory import grant_item
from arcane_server.proto import serverproto_pb2 as pb

TODAY, CLAIMED, EXPIRED_CAN_BUY, EXPIRED_CANNOT_BUY_YET, FUTURE = "today", 3, 4, 5, 6
GEMS = 31
DAY = 86400


def client_day_state(p: pb.Player, d: int) -> str | int:
    """The client's slot state for calendar day `d` (1-based); today's slot is not detailed here."""
    st = p.daily_login_status
    if d == st.starting_day_today:
        return TODAY
    if st.days_claimed_this_month >= d:
        return CLAIMED
    if p.current_calendar_date.day < d:
        return FUTURE
    return EXPIRED_CAN_BUY if st.days_claimed_this_month + 1 == d else EXPIRED_CANNOT_BUY_YET


def plus_slots(p: pb.Player, cal: pb.DailyLogin) -> list[int]:
    """Calendar days drawn with the green "+"."""
    return [d for d in range(1, len(cal.rewards) + 1) if client_day_state(p, d) in (EXPIRED_CAN_BUY, EXPIRED_CANNOT_BUY_YET)]


def buyable_slot(p: pb.Player, cal: pb.DailyLogin) -> int | None:
    return next((d for d in range(1, len(cal.rewards) + 1) if client_day_state(p, d) == EXPIRED_CAN_BUY), None)


def at(y: int, m: int, d: int, hour: int = 12) -> int:
    return int(datetime(y, m, d, hour, tzinfo=timezone.utc).timestamp())


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


@pytest.fixture
def clock(monkeypatch):
    """The server's wall clock (UTC; tests run without a player timezone). Tests list it before `client` so the
    account logs in on the pinned day."""
    now = {"t": at(2026, 11, 18)}
    monkeypatch.setattr(time, "time", lambda: float(now["t"]))
    return now


async def _player(client) -> pb.Player:
    return (await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player


async def _calendar(client) -> pb.DailyLogin:
    return (await client.call("get_daily_login", pb.GetDailyLoginRequest(), pb.GetDailyLoginResponse)).data


async def _claim(client) -> list[tuple[int, int]]:
    res = await client.call("claim_daily_login", pb.ClaimDailyLoginRequest(), pb.ClaimDailyLoginResponse)
    return [(i.id, i.count) for i in res.inventory_delta.items]


async def _buy(client) -> pb.ResponseEnvelope:
    return await client.call_raw("buy_expired_daily_login", pb.BuyExpiredDailyLoginRequest())


def _reward(cal: pb.DailyLogin, d: int) -> tuple[int, int]:
    return cal.rewards[d - 1].item_id, cal.rewards[d - 1].count


def _account(game, client, created: int, gems: int = 500) -> pb.Player:
    p = game.player(client.public_id)
    p.creation_timestamp = created
    p.daily_login_status.Clear()
    grant_item(p, GEMS, gems)
    return p


async def _assert_client_and_server_agree(client, game, cal: pb.DailyLogin) -> pb.Player:
    """The server accepts a buy-back exactly when the client offers one (and refuses it otherwise)."""
    p = await _player(client)
    slot = buyable_slot(p, cal)
    assert bool(home_mod.buyable_expired_login_day(game.player(client.public_id), int(time.time()))) == (slot is not None)
    return p


async def test_account_created_mid_month_buys_back_from_the_2nd(clock, client, game):
    """Created on the 18th: the first claim is day 1's reward; days 2-18 show "+" and are bought back in order."""
    _account(game, client, created=at(2026, 11, 18, 3), gems=2000)
    cal = await _calendar(client)
    p = await _assert_client_and_server_agree(client, game, cal)
    assert p.current_calendar_date.day == 18 and p.daily_login_status.starting_day_today == 1
    assert plus_slots(p, cal) == list(range(2, 19)) and buyable_slot(p, cal) is None  # today's claim comes first
    assert (await _buy(client)).response_code == pb.BAD_REQUEST

    assert (await _claim(client))[:1] == [_reward(cal, 1)]
    for d in range(2, 19):
        p = await _assert_client_and_server_agree(client, game, cal)
        assert plus_slots(p, cal) == list(range(d, 19)) and buyable_slot(p, cal) == d
        res = await client.call("buy_expired_daily_login", pb.BuyExpiredDailyLoginRequest(),
                                pb.BuyExpiredDailyLoginResponse)
        got = [(i.id, i.count) for i in res.inventory_delta.items]
        assert got[0] == _reward(cal, d) and (GEMS, -50) in got
    p = await _assert_client_and_server_agree(client, game, cal)
    assert plus_slots(p, cal) == [] and (await _buy(client)).response_code == pb.BAD_REQUEST

    # the next day it claims the 19th
    clock["t"] += DAY
    p = await _player(client)
    assert plus_slots(p, cal) == [] and p.daily_login_status.starting_day_today == 19
    assert (await _claim(client))[:1] == [_reward(cal, 19)]


async def test_missed_days_stay_buyable(clock, client, game):
    """Claimed on the 10th only, back on the 13th: today's claim first, then the missed days one at a time."""
    _account(game, client, created=at(2026, 11, 10))
    clock["t"] = at(2026, 11, 10)
    cal = await _calendar(client)
    assert (await _claim(client))[:1] == [_reward(cal, 1)]

    clock["t"] = at(2026, 11, 13)
    p = await _assert_client_and_server_agree(client, game, cal)
    st = p.daily_login_status
    assert (st.days_claimed_this_month, st.starting_day_today) == (1, 2)  # today's claim is the 2nd's reward
    assert plus_slots(p, cal) == list(range(3, 14)) and buyable_slot(p, cal) is None
    assert (await _buy(client)).response_code == pb.BAD_REQUEST

    assert (await _claim(client))[:1] == [_reward(cal, 2)]
    p = await _assert_client_and_server_agree(client, game, cal)
    assert buyable_slot(p, cal) == 3

    gems = sum(i.count for i in game.player(client.public_id).item_inventory if i.id == GEMS)
    res = await client.call("buy_expired_daily_login", pb.BuyExpiredDailyLoginRequest(), pb.BuyExpiredDailyLoginResponse)
    got = [(i.id, i.count) for i in res.inventory_delta.items]
    assert got[0] == _reward(cal, 3) and (GEMS, -50) in got
    assert sum(i.count for i in game.player(client.public_id).item_inventory if i.id == GEMS) == gems + sum(
        c for i, c in got if i == GEMS)
    p = await _assert_client_and_server_agree(client, game, cal)
    assert plus_slots(p, cal) == list(range(4, 14)) and buyable_slot(p, cal) == 4


async def test_account_from_an_earlier_month_misses_from_the_1st(clock, client, game):
    """An older account that did not log in this month missed every day before today."""
    _account(game, client, created=at(2026, 9, 1))
    cal = await _calendar(client)
    p = await _player(client)
    assert p.daily_login_status.starting_day_today == 1
    assert plus_slots(p, cal) == list(range(2, 19))
    await _claim(client)
    p = await _assert_client_and_server_agree(client, game, cal)
    assert buyable_slot(p, cal) == 2



@pytest.mark.parametrize("year, month, days", [(2026, 2, 28), (2028, 2, 29), (2026, 11, 30), (2026, 12, 31)])
async def test_every_day_of_the_month_has_its_slot(clock, client, game, year, month, days):
    """The calendar has a slot for each day of the month: each claim is that day's slot, after it HOME neither opens
    nor badges the calendar (the 31st of a 30-slot calendar popped up on every HOME). The
    next month starts over."""
    clock["t"] = at(year, month, 1)
    _account(game, client, created=at(year, month, 1))
    cal = await _calendar(client)
    assert len(cal.rewards) == days
    for d in range(1, days + 1):
        clock["t"] = at(year, month, d)
        p = await _player(client)
        assert p.daily_login_status.starting_day_today == d and home_opens_daily_login(p, clock["t"])
        assert (await _claim(client))[:1] == [_reward(cal, d)]
        p = await _player(client)
        assert not home_opens_daily_login(p, clock["t"]) and plus_slots(p, cal) == []
    clock["t"] = at(year, month, days) + DAY
    p = await _player(client)
    assert p.daily_login_status.starting_day_today == 1 and home_opens_daily_login(p, clock["t"])


STORK_ROBIN_HOOD = 6162303053281304  # outfit token, 100 unlock it
MR_INCREDIBLE = 2827294071974016  # Classic Mr. Incredible outfit token
GOLD, POTIONS, LOYALTY = 13, 26, 6490301028561825
TOKEN_DAYS = (3, 6, 10, 13, 17, 20, 24, 27)

# The original's monthly calendars: the characters / spells
# on the token days, the days after 28, and the month each one serves.
ORIGINAL = {
    "castle_and_olympus": (5, "LUMIERE COGSWORTH MEGARA PHIL PEGASUS LUMIERE COGSWORTH MEGARA", "gold loyalty gems"),
    "world_celebration": (3, "LILY_HOUGHTON MINNIE GOOFY DAISY DONALD PLUTO FRANK_WOLFF MINNIE", "gold loyalty gems"),
    "legendary_heroines": (3, "MULAN SHAN_YU MOANA YZMA MERIDA SHERIFF POCAHONTAS NAMAARI", "gold loyalty gems"),
    "duckburg": (4, "DARKWING SCROOGE GIZMODUCK DONALD DARKWING GIZMODUCK SCROOGE DONALD", "loyalty gems"),
    "pirates": (7, "HOOK JACK_SPARROW SMEE DAVY_JONES HOOK JACK_SPARROW SMEE DAVY_JONES", "loyalty gold gems"),
    "hundred_acre_wood": (8, "HUNNY_POT EEYORE TIGGER POOH HUNNY_POT EEYORE TIGGER POOH", "loyalty gold gems"),
    "toy_box": (9, "VANELLOPE SUGAR_RUSH WILD_IMAGINATION LOTSO OLAF SNOWGIES MANTICORE DAD_MOVES", "loyalty gems"),
    "villains_mr_incredible": (10, "XANATOS HEADLESS_HORSEMAN HORNED_KING QUEEN_OF_HEARTS YZMA OOGIE_BOOGIE PAIN_AND_PANIC "
                    "CHESHIRE_CAT", "loyalty gold outfit"),
    "stork_robin_hood": (11, "", "loyalty outfit"),
    "sensational_six": (11, "MICKEY MINNIE GOOFY PLUTO DONALD DAISY CHIP DALE", "loyalty gems"),
}
ITEM_NAME_KEYS = {  # token -> the name in ORIGINAL
    8856750965227592: "LUMIERE", 6821044605998230: "COGSWORTH", 2096446216433740: "MEGARA", 241173883284706: "PHIL",
    1942856513969530: "PEGASUS",
    2587929473285849: "LILY_HOUGHTON", 5225332957039417: "MINNIE", 5916507052331749: "GOOFY", 8232078859616500: "DAISY",
    5186404846469606: "DONALD", 5286088390629378: "PLUTO", 5199799749733526: "FRANK_WOLFF", 6040517570001758: "MULAN",
    5543463424625676: "SHAN_YU", 3814099292770518: "MOANA", 8380785602867301: "YZMA", 2910263815821737: "MERIDA",
    5119483846087306: "SHERIFF", 2142379036270579: "POCAHONTAS", 6060808516526379: "NAMAARI",
    4252354700696583: "DARKWING", 3912684228307645: "SCROOGE", 5721890487063550: "GIZMODUCK", 1400452231532493: "HOOK",
    37: "JACK_SPARROW", 952448959030330: "SMEE", 956333145208243: "DAVY_JONES", 473667553641516: "HUNNY_POT",
    7097617494817385: "EEYORE", 2728572436468813: "TIGGER", 2124755575455435: "POOH", 5614735748277961: "VANELLOPE",
    2238475701816652: "SUGAR_RUSH", 1954928886370092: "WILD_IMAGINATION", 601589768089692: "LOTSO",
    6123716423516406: "OLAF", 5356224513846272: "SNOWGIES", 36078045317270: "MANTICORE", 842899410965971: "DAD_MOVES",
    4117993560401404: "XANATOS", 5108528655569266: "HEADLESS_HORSEMAN", 2579679074621081: "HORNED_KING",
    545645511357190: "QUEEN_OF_HEARTS", 4653996445097808: "OOGIE_BOOGIE", 6081311395399179: "PAIN_AND_PANIC",
    6248566344206832: "CHESHIRE_CAT", 5613827024296247: "MICKEY", 3165369057378413: "CHIP", 5750479545619797: "DALE",
}
LAST_DAYS = {"gold": (GOLD, 15000), "loyalty": (LOYALTY, 1), "gems": (GEMS, 75)}


def test_the_original_calendars(game):
    """Each calendar is the original's: the November 2020 one's gold / potion / gem days, its own token days and last
    days; every item exists."""
    general = home_mod.login_calendar(home_mod.GENERAL)
    items = game.gamedata.by_id("inventoryItem")
    assert home_mod.calendar_keys() == set(ORIGINAL) | {home_mod.GENERAL}
    for key, (month, tokens, last) in ORIGINAL.items():
        cal = home_mod.login_calendar(key)
        served = home_mod._calendar_doc()["months"][str(month)]
        assert (key in served or key in map(home_mod.outfit_alternative, served)) and all(r.item_id in items and r.count > 0 for r in cal.rewards), key
        assert [_reward(cal, d) for d in range(1, 29) if d not in TOKEN_DAYS] == \
            [_reward(general, d) for d in range(1, 29) if d not in TOKEN_DAYS], key
        if tokens:
            assert [ITEM_NAME_KEYS.get(cal.rewards[d - 1].item_id) for d in TOKEN_DAYS] == tokens.split(), key
            assert all(_reward(cal, d)[1] == 1 for d in TOKEN_DAYS), key
        outfit = {"villains_mr_incredible": (MR_INCREDIBLE, 100), "stork_robin_hood": (STORK_ROBIN_HOOD, 60)}.get(key)
        assert [_reward(cal, d) for d in range(29, len(cal.rewards) + 1)] == \
            [outfit if w == "outfit" else LAST_DAYS[w] for w in last.split()], key


def test_november_has_the_stork_robin_hood_calendar():
    """November 2022: 5 Stork Robin Hood outfit tokens on every token day and 60 on day 30
    (100 in all)."""
    nov = home_mod.login_calendar("stork_robin_hood")
    tokens = {d: r.count for d, r in enumerate(nov.rewards, 1) if r.item_id == STORK_ROBIN_HOOD}
    assert tokens == {**{d: 5 for d in TOKEN_DAYS}, 30: 60} and sum(tokens.values()) == 100
    assert home_mod.outfit_token("stork_robin_hood") == (STORK_ROBIN_HOOD, 100)
    assert home_mod.outfit_token("villains_mr_incredible") == (MR_INCREDIBLE, 100)


@pytest.mark.parametrize("year", [2026, 2027, 2028, 2029])
def test_each_month_serves_its_calendar(year):
    """A month serves its own calendar every year (March: 2022's and 2023's in turn), the others the November 2020
    one."""
    want = {3: "world_celebration" if year % 2 == 0 else "legendary_heroines", 4: "duckburg", 5: "castle_and_olympus", 7: "pirates", 8: "hundred_acre_wood", 9: "toy_box",
            10: "villains_mr_incredible", 11: "stork_robin_hood"}
    for month in range(1, 13):
        assert home_mod.month_calendar(year, month) == want.get(month, home_mod.GENERAL), (year, month)


def test_a_calendar_fits_its_month():
    """A 31-day month gets a Loyalty Coin before the last day (March 2022: 29 gold 15,000, 30 Loyalty Coin, 31 gems
    75); February keeps the last four days."""
    general = [_reward(home_mod.login_calendar(home_mod.GENERAL), d) for d in range(1, 31)]
    long = home_mod.login_calendar(home_mod.GENERAL, 31)
    assert [_reward(long, d) for d in range(1, 32)] == general[:29] + [(LOYALTY, 1), (GEMS, 75)]
    assert [_reward(home_mod.login_calendar("world_celebration", 31), d) for d in range(29, 32)] == \
        [(GOLD, 15000), (LOYALTY, 1), (GEMS, 75)]
    for days in (28, 29):
        feb = home_mod.login_calendar(home_mod.GENERAL, days)
        assert [_reward(feb, d) for d in range(1, days + 1)] == general[:days - 4] + general[-4:]
        assert sum(n for i, n in general[:days - 4] + general[-4:] if i == GEMS) == 10 + 15 + 20 + 30 + 75


async def test_a_november_of_check_ins_unlocks_stork_robin_hood(clock, client, game):
    """The player's month picks the calendar: November's popup shows the outfit calendar and its 30 claims give the
    100 tokens; December is back to the usual calendar."""
    clock["t"] = at(2026, 11, 1)
    _account(game, client, created=at(2026, 11, 1))
    cal = await _calendar(client)
    assert cal == home_mod.login_calendar("stork_robin_hood", 30)
    got = 0
    for d in range(1, 31):
        clock["t"] = at(2026, 11, d)
        await _player(client)
        got += sum(n for i, n in await _claim(client) if i == STORK_ROBIN_HOOD)
    assert got == 100
    clock["t"] = at(2026, 12, 1)
    await _player(client)
    assert await _calendar(client) == home_mod.login_calendar(home_mod.GENERAL, 31) != cal


@pytest.mark.parametrize("month, outfit, owner", [(10, MR_INCREDIBLE, "general"), (11, STORK_ROBIN_HOOD, "sensational_six")])
async def test_an_outfit_owner_gets_another_calendar(clock, client, game, month, outfit, owner):
    """A player who owns the month's outfit gets the other calendar (October: the usual one, November: 2023's
    Sensational Six), and no calendar mail; one who holds fewer tokens gets the outfit calendar."""
    days = 31 if month == 10 else 30
    clock["t"] = at(2026, month, 2)
    p = _account(game, client, created=at(2026, 1, 1))
    grant_item(p, outfit, 100)
    game.save(client.public_id)
    assert await _calendar(client) == home_mod.login_calendar(owner, days)
    assert not await _calendar_mail(client)


async def test_the_month_keeps_its_calendar(clock, client, game):
    """An outfit bought mid-month does not swap the calendar: the month keeps the one it started with (its mail
    too); the next November, still owning it, the player gets the other one."""
    clock["t"] = at(2026, 11, 1)
    _account(game, client, created=at(2026, 1, 1))
    game.save(client.public_id)
    cal = await _calendar(client)
    assert cal == home_mod.login_calendar("stork_robin_hood", 30) and len(await _calendar_mail(client)) == 1
    await _claim(client)
    grant_item(game.player(client.public_id), STORK_ROBIN_HOOD, 100)
    game.save(client.public_id)
    clock["t"] = at(2026, 11, 2)
    await _player(client)
    assert await _calendar(client) == cal
    assert (await _claim(client))[:1] == [_reward(cal, 2)]
    clock["t"] = at(2027, 11, 1)
    await _player(client)
    assert await _calendar(client) == home_mod.login_calendar("sensational_six", 30)


async def _calendar_mail(client) -> list[pb.InboxMessage]:
    res = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    return [m for m in res.messages if m.subject_key.startswith("DAILY_LOGIN_INBOX_OUTFIT")]


@pytest.mark.parametrize("tz, utc_day, utc_hour, month", [("Asia/Taipei", (2026, 10, 31), 18, 11),
                                                         ("Pacific/Honolulu", (2026, 11, 1), 6, 10)])
async def test_the_mail_follows_the_players_month(clock, client, game, monkeypatch, tz, utc_day, utc_hour, month):
    """The calendar and its mail take the player's month: in Taipei November starts 8 hours before UTC, in Honolulu
    10 hours after; the mail is that month's calendar's and leaves when the player's month ends."""
    from datetime import datetime as dt
    from zoneinfo import ZoneInfo

    monkeypatch.setattr(game, "timezone", lambda public_id: tz)
    clock["t"] = at(*utc_day, hour=utc_hour)
    _account(game, client, created=at(2026, 1, 1))
    game.save(client.public_id)
    key = {10: "villains_mr_incredible", 11: "stork_robin_hood"}[month]
    assert await _calendar(client) == home_mod.login_calendar(key, 31 if month == 10 else 30)
    mail = await _calendar_mail(client)
    nxt = dt(2026, month + 1, 1, tzinfo=ZoneInfo(tz))
    assert [(m.subject_key, m.expiry_timestamp) for m in mail] == \
        [(home_mod.calendar_mail(key)[0], int(nxt.timestamp()))]


async def test_nothing_left_to_claim_never_opens_the_calendar(clock, client, game):
    """Every slot claimed before the month is over (an account imported into a new install, whose calendar starts
    the month again, brings the days it had claimed): from the next day on nothing is left to claim, and HOME neither
    opens nor badges the calendar. The next month starts a new one."""
    clock["t"] = at(2026, 12, 23)
    _account(game, client, created=at(2026, 12, 1))
    cal = await _calendar(client)
    st = game.player(client.public_id).daily_login_status
    st.days_claimed_this_month = len(cal.rewards)
    st.today_claimed = st.today_bonus_granted = True
    st.today_bonus_eligibility_timestamp = clock["t"]
    game.save(client.public_id)
    for d in range(24, 32):
        clock["t"] = at(2026, 12, d)
        p = await _player(client)
        assert not home_opens_daily_login(p, clock["t"]), d
        assert p.daily_login_status.today_claimed and p.daily_login_status.today_bonus_granted
        assert client_day_state(p, len(cal.rewards)) == TODAY and plus_slots(p, cal) == []
        quest = next(a for a in p.activities if a.name == "DAILY_COMPLETE_LOGIN_NAME")
        assert quest.current_value == quest.required_value, d  # nothing to collect: "Collect Daily Check-in Reward" is done
        await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=quest.definition_id), pb.ClaimActivityResponse)
        assert "DAILY_COMPLETE_LOGIN_NAME" not in {a.name for a in (await _player(client)).activities}, d
        for rpc, req in (("claim_daily_login", pb.ClaimDailyLoginRequest()),
                         ("claim_daily_login_bonus", pb.ClaimDailyLoginBonusRequest()),
                         ("buy_expired_daily_login", pb.BuyExpiredDailyLoginRequest())):
            assert (await client.call_raw(rpc, req)).response_code == pb.BAD_REQUEST, (d, rpc)
    clock["t"] = at(2027, 1, 1)
    p = await _player(client)
    assert home_opens_daily_login(p, clock["t"]) and p.daily_login_status.days_claimed_this_month == 0
    assert next(a for a in p.activities if a.name == "DAILY_COMPLETE_LOGIN_NAME").current_value == 0
    assert (await _claim(client))[:1] == [_reward(await _calendar(client), 1)]
