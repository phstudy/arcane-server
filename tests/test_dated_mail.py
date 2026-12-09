"""Dated announcement mail (feature_mail.Dated / register_dated): the client's mails the original sent on a date of the
2023-24 calendar (store sales and ad chests: handlers/store_mail.py; the Gear Tab, the monthly calendar outfits, the
UNLEASH discounts, the limited-time quests, the Incredibles 2x drop, the Jafar raid launch), seen the way the client
sees them: in the inbox over their window every year, once, with nothing attached, and gone when it ends."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from arcane_server.app import GAME
from arcane_server import bonus_loot, store_gear  # noqa: F401  (they register their mail on import)
from arcane_server.handlers import feature_mail, inbox_store, login_calendars, raids, social_pvp, store_mail  # noqa: F401
from arcane_server.handlers.feature_mail import DATED_TZ
from arcane_server.clock import zone
from arcane_server.content_data import client_key
from arcane_server.proto import serverproto_pb2 as pb

YEAR = 2027  # a fixed year of the game calendar; the windows repeat every year

# Every Dated row and its window, as the sources give it (store_mail.py, the modules' comments): (source, prefix) ->
# (first, last) ((month, day), Pacific).
EXPECTED: dict[tuple[str, str], tuple[tuple[int, int], tuple[int, int]]] = {
    ("store", "INBOX_EVENT_202301_WINTERADCHEST_NEW"): ((1, 10), (1, 19)),
    ("store", "INBOX_EVENT_202301_INFERNOADCHEST"): ((1, 24), (1, 30)),
    ("store", "INBOX_EVENT_202302_VALENTINEADCHEST"): ((2, 9), (2, 18)),
    ("store", client_key("anniversary_ad_chest_mail")): ((3, 10), (3, 19)),
    ("store", "INBOX_EVENT_202304_SPRING_ADCHEST"): ((4, 12), (4, 21)),
    ("store", "INBOX_EVENT_202305_MOTHERSDAY_ADCHEST"): ((5, 13), (5, 22)),
    ("store", "INBOX_EVENT_202306_FATHERSDAY_ADCHEST"): ((6, 19), (6, 28)),
    ("store", "INBOX_EVENT_202307_FRIENDSHIPDAY_ADCHEST"): ((7, 25), (7, 31)),
    ("store", "INBOX_EVENT_202306_PAWPARTY_ADCHEST"): ((8, 13), (8, 22)),
    ("store", "INBOX_EVENT_202309_PIXARFEST_ADCHEST"): ((9, 10), (9, 19)),
    ("store", "INBOX_EVENT_202311_FRIENDSGIVING_ADCHEST"): ((11, 22), (11, 28)),
    ("store", "INBOX_EVENT_202301_FLASH"): ((1, 14), (1, 17)),
    ("store", "INBOX_EVENT_202301_T9GEAR_FLASH"): ((1, 24), (1, 31)),
    ("store", client_key("anniversary_flash_sale_mail")): ((3, 8), (3, 11)),
    ("store", "INBOX_EVENT_202304_FLASH"): ((4, 6), (4, 9)),
    ("store", "INBOX_EVENT_202207_FIREWORKSFLASH"): ((7, 3), (7, 9)),
    ("store", "INBOX_EVENT_202310_HALLOWEEN_FLASH"): ((10, 27), (10, 30)),
    ("store", "INBOX_EVENT_202311_FRIENDSGIVING_FLASH"): ((11, 25), (11, 28)),
    ("store", "INBOX_EVENT_202312_NEWYEAR_FLASH"): ((12, 30), (1, 2)),
    ("store", "INBOX_EVENT_202310_GEM_SALE_BONUS"): ((9, 26), (9, 27)),
    ("store", "INBOX_EVENT_202305_JASMINE_ANNIVERSARY_OUTFIT_SALE"): ((3, 15), (3, 21)),
    ("store", "INBOX_EVENT_202305_GREYSUIT_MRSINCREDIBLE_SALE"): ((5, 23), (5, 28)),
    ("store", "INBOX_EVENT_202309_EVILQUEEN_SALE"): ((9, 14), (9, 17)),
    ("store", "INBOX_EVENT_202309_EDNAMODE_SALE"): ((9, 22), (9, 25)),
    ("store", "INBOX_EVENT_202309_PLATINUM_MICKEY_SALE"): ((11, 26), (11, 30)),
    ("store", "INBOX_EVENT_202304_SPRINGROARSTART"): ((4, 11), (4, 18)),
    ("store", "INBOX_EVENT_202304_SPRINGROAR_GUMMI"): ((4, 18), (4, 24)),
    ("store", "INBOX_EVENT_202310_HAUNTED_ARENA_TALISMAN"): ((10, 22), (10, 31)),
    ("store_gear", "INBOX_EVENT_202307_STORETAB_UPDATE"): ((7, 18), (7, 24)),
    ("daily_login_calendar", "DAILY_LOGIN_INBOX_OUTFIT_PALACE_GOWN_TIANA"): ((10, 1), (10, 31)),
    ("daily_login_calendar", "DAILY_LOGIN_INBOX_OUTFIT_SANTA_JACK"): ((12, 1), (12, 31)),
    ("social_pvp", "INBOX_EVENT_202402_UNLEASH_DISCOUNT"): ((2, 13), (2, 20)),
    ("social_pvp", "INBOX_EVENT_202311_UNLEASH_DISCOUNT"): ((11, 21), (11, 28)),
    ("daily_quests", client_key("anniversary_quests_mail")): ((3, 10), (3, 31)),
    ("daily_quests", "INBOX_EVENT_202309_PIXARFEST_QUESTS"): ((9, 10), (9, 19)),
    ("daily_quests", "INBOX_EVENT_202012_WINTERDAILYQUEST"): ((12, 1), (12, 31)),
    ("bonus_loot_mail", "INBOX_EVENT_202302_PIXAR_INCREDIBLES_2XDROP"): ((6, 15), (6, 15)),
    ("raid_launch", "INBOX_EVENT_202312_JAFAR_RAID_LAUNCH"): ((12, 19), (1, 1)),
}


def _midnight(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=zone(DATED_TZ)).timestamp())


def _window(spec) -> tuple[int, int]:
    """(begin, end exclusive) game time of the YEAR window of `spec`."""
    (m0, d0), (m1, d1) = spec
    first, last = date(YEAR, m0, d0), date(YEAR + ((m1, d1) < (m0, d0)), m1, d1)
    return _midnight(first), _midnight(last + timedelta(days=1))


def test_declared_rows():
    got = {(name, m.prefix): (m.first, m.last)
           for name, rows in feature_mail.DATED.items() for m in rows}
    assert got == EXPECTED


def test_windows_across_the_year_end():
    spans = {m.prefix: m for rows in feature_mail.DATED.values() for m in rows}
    flash = spans["INBOX_EVENT_202312_NEWYEAR_FLASH"]
    for day in (date(YEAR, 12, 30), date(YEAR + 1, 1, 1), date(YEAR + 1, 1, 2)):
        assert flash.window(_midnight(day) + 3600) == (_midnight(date(YEAR, 12, 30)), _midnight(date(YEAR + 1, 1, 3)))
    assert flash.window(_midnight(date(YEAR + 1, 1, 3)) + 3600) is None
    assert flash.window(_midnight(date(YEAR, 12, 29)) + 3600) is None


@pytest.fixture
def veteran(client):
    """A player who reached every feature the mails need (store, daily login, Friendly Brawls, raids, bonus loot)."""
    g = client.http.app[GAME]
    p = g.player(client.public_id)
    p.level = 80
    g.save(client.public_id)
    return g


@pytest.mark.parametrize("key", list(EXPECTED), ids=[p for _, p in EXPECTED])
async def test_in_the_inbox_over_its_window(client, veteran, monkeypatch, key):
    _, prefix = key
    subject, body = feature_mail.pair(prefix)
    begin, end = _window(EXPECTED[key])

    async def mine(t: int) -> list[pb.InboxMessage]:
        monkeypatch.setattr(inbox_store, "_now", lambda: t)
        res = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        return [m for m in res.messages if m.subject_key == subject]

    assert await mine(begin - 60) == []
    first = await mine(begin + 60)
    assert len(first) == 1 and first[0].body_key == body
    assert not first[0].attachments and not first[0].additional_parameters  # carries nothing
    assert len(await mine(end - 60)) == 1  # once per window
    assert await mine(end + 60) == []  # gone when it ends
