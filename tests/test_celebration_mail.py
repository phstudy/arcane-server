"""Celebration announcement mail (feature_mail sources of festivals, bonus_loot and mystic_leap): the client's mails
that announce a dated celebration the server runs, seen the way the client sees it. Each is in the inbox from the
start of the window its body names (the run the owning module serves) until that window ends, once per run, with
no attachments, and absent outside it."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from arcane_server import bonus_loot
from arcane_server.app import GAME
from arcane_server.content_data import client_key
from arcane_server.handlers import feature_mail, festivals, inbox_store, mystic_leap
from arcane_server.proto import serverproto_pb2 as pb

PT = ZoneInfo("America/Los_Angeles")
YEAR = 2027  # a fixed year of the yearly calendar (the mails recur every year)


def _pt(*args) -> int:
    return int(datetime(*args, tzinfo=PT).timestamp())


def _bonus_window(kind: bonus_loot.Kind, d: date) -> tuple[int, int]:
    """(begin, end) of the bonus of `kind` on game-calendar day `d` (the player's time zone, as bonus_loot runs)."""
    noon = bonus_loot._midnight(d) + 12 * 3600
    b = next(x for x in bonus_loot.active(noon) if x.kind is kind)
    return b.begin, b.end


def _windows() -> dict[str, tuple[int, int]]:
    """subject key -> (begin, end exclusive) game time of the run the mail announces, in YEAR."""
    jan17 = next(s for s in mystic_leap.SALES if (s.month, s.day) == (1, 17))
    return {
        # festivals.py: the anniversary / Paw Party Club Expedition bonuses ("March 25 - 31", "August 21 - 27")
        client_key("anniversary_expedition_mail_subject"): (_pt(YEAR, 3, 25), _pt(YEAR, 4, 1)),
        "INBOX_EVENT_202308_PAWPARTY_EXPEDITION_SUBJECT": (_pt(YEAR, 8, 21), _pt(YEAR, 8, 28)),
        # festivals.py: the Haunted Arena packs, from the day the body names ("October 06 - 31") to the sale's end
        "INBOX_EVENT_202110_HAUNTED_START_SUBJECT": (_pt(YEAR, 10, 6), _pt(YEAR, 11, 1)),
        # bonus_loot.CELEBRATIONS: the day of each token drop
        "INBOX_EVENT_202309_PIXARFEST_2XDROP_SUBJECT": _bonus_window(bonus_loot.SEPTEMBER_FEST_2023, date(YEAR, 9, 5)),
        "INBOX_EVENT_202309_PIXARFEST_ONWARD_2XDROP_SUBJECT": _bonus_window(bonus_loot.ONWARD, date(YEAR, 9, 7)),
        "INBOX_EVENT_202309_BH6_2XDROP_SUBJECT": _bonus_window(bonus_loot.BIG_HERO_6, date(YEAR, 9, 7)),
        "INBOX_EVENT_202401_3XDROP_MINNIE_SUBJECT": _bonus_window(bonus_loot.MINNIE_3X, date(YEAR, 1, 22)),
        # mystic_leap.SALES: the January sale ("January 17 - 22")
        "INBOX_EVENT_202401_MYSTIC_LEAP_SUBJECT": mystic_leap.sale_window(YEAR, jan17),
    }


WINDOWS = _windows()


@pytest.fixture
def at(client, monkeypatch):
    """at(t) -> the inbox (subject -> messages) as the client lists it at game time t."""

    async def inbox(t: int) -> dict[str, list[pb.InboxMessage]]:
        monkeypatch.setattr(inbox_store, "_now", lambda: t)
        res = await client.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        out: dict[str, list[pb.InboxMessage]] = {}
        for m in res.messages:
            out.setdefault(m.subject_key, []).append(m)
        return out

    return inbox


@pytest.fixture
def veteran(client):
    """A player who reached every feature (Club Expedition, Mystic Leap at 70, bonus loot, the store)."""
    game = client.http.app[GAME]
    game.player(client.public_id).level = 80
    game.save(client.public_id)


def test_the_windows_match_the_mail_bodies():
    """The served runs are the ones the bodies name (the owning modules' schedules, not a copy)."""
    assert WINDOWS["INBOX_EVENT_202401_MYSTIC_LEAP_SUBJECT"] == (_pt(YEAR, 1, 17), _pt(YEAR, 1, 23))
    for subject, (begin, end) in WINDOWS.items():
        assert begin < end, subject


@pytest.mark.parametrize("subject", sorted(WINDOWS))
async def test_mail_is_in_the_inbox_while_its_celebration_runs(subject, client, veteran, at):
    begin, end = WINDOWS[subject]
    body = subject.removesuffix("_SUBJECT") + "_BODY"
    assert subject not in await at(begin - 3600)  # not before

    inbox = await at(begin + 3600)
    assert [(m.subject_key, m.body_key) for m in inbox.get(subject, [])] == [(subject, body)]
    m = inbox[subject][0]
    assert not m.attachments and m.expiry_timestamp == end

    again = await at(end - 3600)  # once per run however often the inbox is looked at
    assert len(again.get(subject, [])) == 1
    assert subject not in await at(end + 3600)  # gone with its run


async def test_no_mail_before_the_feature_is_unlocked(client, at):
    """Mystic Leap needs level 70 (its lockable feature): a new player is not told about bundles it cannot see."""
    begin, _ = WINDOWS["INBOX_EVENT_202401_MYSTIC_LEAP_SUBJECT"]
    assert "INBOX_EVENT_202401_MYSTIC_LEAP_SUBJECT" not in await at(begin + 3600)


def test_every_celebration_mail_is_declared_with_existing_texts(client):
    game = client.http.app[GAME]
    declared = {subject for _, subject, _, _ in feature_mail.declared(game)}
    assert set(WINDOWS) <= declared
    assert not [p for p in feature_mail.content_problems(game)
                if p.split(" mail")[0] in {"festival", "festival_expedition", "bonus_loot", "mystic_leap"}]


def test_a_mail_names_a_window_inside_its_festival():
    """Startup check: a festival's store mail starts inside the festival's sale."""
    assert festivals.mail_problems() == []
