"""Gift Drops (handlers/gift_drops.py): the 2023-24 celebrations' daily / twice-a-day inbox gifts."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from arcane_server.handlers import gift_drops as gd
from arcane_server.handlers import inbox_store
from arcane_server.proto import serverproto_pb2 as pb


def _keys(d: date) -> list[str]:
    return [x.drop.key for x in gd.drops_on(d)]


def test_days_follow_the_2023_24_announcements_every_year():
    for year in (2026, 2027):
        assert _keys(date(year, 8, 13)) == [] and _keys(date(year, 8, 22)) == []
        assert all(_keys(date(year, 8, d)) == ["paw_party"] for d in range(14, 22))  # 8/14 - 8/21
        assert all(_keys(date(year, 9, d)) == ["pixar_fest"] for d in range(5, 12))  # 9/05 - 9/11
        assert _keys(date(year, 9, 4)) == [] and _keys(date(year, 9, 12)) == []
        assert _keys(date(year, 10, 31)) == ["haunted"] and _keys(date(year, 11, 1)) == []
        assert _keys(date(year, 4, 18)) == ["spring", "spring"]  # 7-9 AM and 7-9 PM PT
    assert sorted(_keys(date(2027, 1, 1))) == ["jafar_raid", "new_year"]  # the raid's run reaches into January
    assert _keys(date(2027, 1, 2)) == ["new_year"]


def test_paw_party_drops_paw_coins_once_a_day_all_day():
    (x,) = gd.drops_on(date(2027, 8, 15))
    assert x.gift == (gd.PAW_COINS, gd.COINS)
    start = datetime.fromtimestamp(x.at, gd.PACIFIC)
    assert (start.hour, start.minute) == (0, 0) and x.until - x.at == 86400
    assert x in gd.open_drops(x.at + 23 * 3600, 7200)  # all day, even with the 2-hour claim time
    assert x not in gd.open_drops(x.until, 7200)


def test_anniversary_drops_in_the_morning_and_evening_windows():
    morning, evening = gd.drops_on(date(2027, 3, 12))
    assert [datetime.fromtimestamp(t, gd.PACIFIC).hour for t in (morning.at, morning.until, evening.at, evening.until)] \
        == [7, 9, 19, 21]
    assert morning not in gd.open_drops(morning.at + 2 * 3600, 7200)  # multiplayer: the 2-hour window
    assert morning in gd.open_drops(morning.at + 2 * 3600, 86400)  # single-player: claimable a day


async def _inbox(client, monkeypatch, t: int) -> list[pb.InboxMessage]:
    for mod in (gd, inbox_store):
        monkeypatch.setattr(mod, "_now", lambda: t)
    return list((await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)).messages)


async def test_pixar_fest_mail_comes_once_a_day_and_can_be_claimed(client, monkeypatch):
    soon = await _inbox(client, monkeypatch, gd.drops_on(date(2027, 9, 5))[0].at - 3600)  # the day before
    assert [m.subject_key for m in soon if m.id.startswith("giftdrop:pixar_fest")] == [
        "INBOX_EVENT_202309_PIXARFEST_GIFTDROPSOON_SUBJECT"]
    days = [gd.drops_on(date(2027, 9, d))[0] for d in (5, 6)]
    for x in days:
        for _ in range(2):  # looked at twice: one mail
            mail = [m for m in await _inbox(client, monkeypatch, x.at + 600) if m.id == f"giftdrop:pixar_fest:{x.at}"]
            assert len(mail) == 1
        m = mail[0]
        assert (m.subject_key, m.body_key) == ("INBOX_EVENT_202309_PIXARFEST_GIFTDROP_SUBJECT",
                                               "INBOX_EVENT_202309_PIXARFEST_GIFTDROP_BODY")
        assert [(a.id, a.count) for a in m.attachments] == [x.gift]
        res = await client.call("mark_inbox_message_as_claimed", pb.InboxMarkAsClaimedRequest(message_id=m.id),
                                pb.InboxMarkAsClaimedResponse)
        assert sum(i.count for i in res.inventory_delta.items if i.id == x.gift[0]) == x.gift[1]
    assert days[0].gift != days[1].gift  # the gifts rotate


@pytest.mark.parametrize("key", [g.key for g in gd.DROPS])
def test_every_gift_drop_is_on_the_news_schedule(client, key):
    from arcane_server import schedule
    from arcane_server.app import GAME

    g = next(g for g in gd.DROPS if g.key == key)
    t = gd.drops_on(date(2027, *g.first))[0].at
    items = schedule.gift_drop_source(client.http.app[GAME], t, t + 1)
    assert [(it.name, it.desc) for it in items if it.key.startswith(f"gift_drop:{key}:")] == [(g.subject_key, g.body_key)]


def test_texts_and_items_exist(client):
    from arcane_server.app import GAME

    assert gd.content_problems(client.http.app[GAME]) == []
