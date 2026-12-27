"""Weeks of play, visit by visit (tests/long_play.py): no reward missed or paid twice, no popup without a reason."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from long_play import LongPlay

NOON = datetime(2023, 12, 1, 12, tzinfo=UTC)


def check(play: LongPlay, *gone_through: str) -> None:
    """No problem, and the run met what it is there for (a run without a single reward would prove nothing)."""
    play.settle()
    assert not play.problems, f"{dict(play.seen)}\n" + "\n".join(map(str, play.problems))
    assert all(play.seen[k] for k in ("visits", "calendar claims", "mail rewards", "event battles", "tower floors",
                                         "daily quests", *gone_through)), dict(play.seen)


@pytest.mark.parametrize("speed", [1, 7])  # 3: the runs below
async def test_a_visit_every_day_for_two_months(aiohttp_client, settings, speed):
    async with LongPlay(aiohttp_client, settings, epoch=NOON, speed=speed) as play:
        await play.days(62)
        check(play, "tournament rewards", "war chests", "event progress kept", "tower progress kept")
        assert play.seen["calendar claims"] == play.seen["visits"] == 63


async def test_the_app_closed_after_every_visit(aiohttp_client, settings):
    async with LongPlay(aiohttp_client, settings, epoch=NOON, speed=3, restart_every=1) as play:
        await play.days(21)
        check(play, "tournament rewards", "war chests")


@pytest.mark.parametrize("every", [timedelta(days=3), timedelta(days=5, hours=7), timedelta(hours=7)],
                         ids=["every-3-days", "every-5-days-shifting", "several-a-day"])
async def test_other_rhythms(aiohttp_client, settings, every):
    """Days away (missed calendar days, several payouts at once, wars played without the player) and several visits a
    day at shifting hours (a second visit finds nothing to claim)."""
    async with LongPlay(aiohttp_client, settings, epoch=NOON, speed=3) as play:
        await play.days(60 if every > timedelta(days=1) else 12, every)
        check(play, "tournament rewards")


@pytest.mark.parametrize("hour,minute", [(20, 59), (21, 1), (23, 59), (0, 1)])
async def test_visits_at_the_edge_of_a_reset(aiohttp_client, settings, hour, minute):
    """Always just before or after the tournament's payout (9 pm) or the daily reset (midnight)."""
    async with LongPlay(aiohttp_client, settings, epoch=NOON.replace(hour=hour, minute=minute)) as play:
        await play.days(14)
        check(play, "tournament rewards")


async def test_chests_left_for_later_pile_up(aiohttp_client, settings):
    """Three weeks of wars without opening a chest, then all of them, one after another."""
    async with LongPlay(aiohttp_client, settings, epoch=NOON, speed=3) as play:
        play.opens_chests = False
        await play.days(21)
        play.opens_chests = True
        await play.visit()
        assert play.seen["war chests"] >= 5
        check(play)


async def test_an_account_moved_to_a_new_install(aiohttp_client, settings, tmp_path):
    """Exported and imported into a new install late in the month: the new install's month starts again, the days
    claimed come along, so every reward is claimed long before that month is over."""
    async with LongPlay(aiohttp_client, settings, epoch=NOON, speed=3) as play:
        await play.days(23)
        await play.reinstall(tmp_path / "new.sqlite3")
        await play.days(36)
        check(play, "tournament rewards", "war chests")


async def test_the_speed_changed_on_the_way(aiohttp_client, settings):
    async with LongPlay(aiohttp_client, settings, epoch=NOON) as play:
        for speed in (1, 7, 3, 1):
            await play.set_speed(speed)
            await play.days(6)
        check(play, "tournament rewards", "war chests")
