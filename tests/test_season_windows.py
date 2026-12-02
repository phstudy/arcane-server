"""Season windows at every point of the game calendar, the way the client reads them (tests/client_model.py).

A fresh install's game calendar starts at Settings.game_epoch (2023-12-01 Pacific, clock.py), but the PvP seasons were
counted from 2024-01-01 and clamped there, so in the game's first month the season served had not started yet: the
result screen (start <= now < end) showed "NEXT SEASON BEGINS IN" while the lobby (end > now) showed the season
running. The other test files run the calendar at real time (conftest settings: game_epoch None), which is why none of
them saw it; these tests run the server at the calendar starts a player can meet.

Modes and what their result screens read: PvP Arena and Friendly Brawl, the PvP season of pvp_rank_reward_preview;
Summoner Showdown, its round's end, the round itself listed by the limited time arena RPCs; the Sorcerer's Tournament
and Club Conquest result screens read no season window.
"""

from __future__ import annotations

import dataclasses
import time
import uuid
from datetime import UTC, datetime

import pytest
import time_machine
from client_model import pvp_season_view
from conftest import TEST_NOW, GameClient
from test_pvp import pvp_fight

from arcane_server import clock
from arcane_server.app import GAME, create_app
from arcane_server.clock import DEFAULT_EPOCH, zone
from arcane_server.config import load_toggles
from arcane_server.handlers import leaderboards as lc
from arcane_server.handlers import pvp
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.proto import serverproto_pb2 as pb


@pytest.fixture(autouse=True)
def _battle_server(battle_server):
    """PvP battles report through the (fake) battle server, as in tests/test_pvp.py."""


@pytest.fixture(autouse=True)
def _ladder_only(ladder_opponents):
    """Opponents from the synthetic ladder only, as in tests/test_pvp.py."""


def _utc(*a) -> int:
    return int(datetime(*a, tzinfo=UTC).timestamp())


# Game calendar starts: the default (a fresh database, every offline install), the last second of a month and the
# first of the next before and at the old season epoch, a month boundary later, and real time (the tests' default).
STARTS = {"default game_epoch 2023-12-01": DEFAULT_EPOCH + 2 * 3600,
          "2023-12-31 23:59:59": _utc(2023, 12, 31, 23, 59, 59), "2024-01-01 00:00": _utc(2024, 1, 1),
          "2024-06-30 23:59:59": _utc(2024, 6, 30, 23, 59, 59), "real time": None}


@pytest.fixture(params=list(STARTS.values()), ids=list(STARTS))
async def at_start(request, aiohttp_client, settings):
    """A logged-in client of a server whose game calendar starts at the parameter (game speed 1). Real time stands
    still: a start one second before a month's end must not cross into the next season while the test runs."""
    with time_machine.travel(TEST_NOW, tick=False):
        server = await aiohttp_client(create_app(dataclasses.replace(settings, game_epoch=request.param)))
        c = await GameClient(server, "season-" + uuid.uuid4().hex).login()
        yield c
        await c.ws.close()


async def test_pvp_and_brawl_result_screens_show_the_running_season(at_start):
    """The result screens of PvP Arena and Friendly Brawl read the season from pvp_rank_reward_preview: at every point
    of the game calendar a season is running (active), and the lobby's "SEASON ENDS IN" counts to the same end."""
    c = at_start
    prev = await c.call("pvp_rank_reward_preview", pb.PvpRankRewardPreviewRequest(), pb.PvpRankRewardPreviewResponse)
    now = int(time.time())  # the client's synced real time; the answer's times are real time (wire_time)
    assert pvp_season_view(prev, now) == ("active", prev.season_end_time), (
        f"season {prev.season_start_time}..{prev.season_end_time} does not contain now {now}: the result screen "
        "would show NEXT SEASON BEGINS IN")
    assert prev.season_end_time - now <= 31 * 86400  # one calendar month at most


async def test_a_new_season_shows_its_reset_trophies_from_login_on(at_start):
    """When a season is over the player stays at the league's entry point. An account last seen in another season
    (6,350 trophies, Champion) sees the reset score as soon as the client loads the player (lobby and home read
    Player.pvp_score), not first on the result of the next battle (6,350 -> 6,010 after a win); the win then adds the
    league's points to it."""
    c = at_start
    g = c.http.app[GAME]
    gd = g.gamedata
    p = g.player(c.public_id)
    other = next(r for r in gd.table("pvpSeason")
                 if int(r["id"]) != int(pvp.season_row(gd, pvp.season_index(pvp._now()))["id"]))
    p.pvp_score.current_season_id, p.pvp_score.current_season_score = int(other["id"]), 6350
    g.save(c.public_id)
    shown = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player.pvp_score
    assert (shown.current_season_score, shown.prev_season_score) == (6000, 6350)  # Champion's scoreAfterSeasonReset
    won = await pvp_fight(c, True)
    assert won.is_winner and won.pvp_score.current_season_score == 6010  # Champion: +10
    again = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player.pvp_score
    assert again.current_season_score == 6010 and again.prev_season_score == 6350  # no second reset


def test_summoner_showdown_runs_in_the_game_calendars_first_month():
    """The game calendar starts 2023-12-01; the December 2023 Showdown rounds were Fridays 12/8, 12/15, 12/22 and
    12/29, the result screen counting to the running round's end. Rounds were counted from 2024-01 and clamped there,
    so the game's first month had none."""
    clock.install(clock.IDENTITY)  # game time = real time: the calendar dates themselves
    t = load_toggles("single", {})
    days = []
    for day in (8, 15, 22, 29):
        now = int(datetime(2023, 12, day, 12, tzinfo=zone(ss.PT)).timestamp())
        running = [r for r in ss.rounds_at(t, now) if r.start <= now < r.end]
        assert len(running) == 1, f"no Summoner Showdown round running on 2023-12-{day}"
        d = datetime.fromtimestamp(running[0].start, zone(ss.PT))
        days.append((d.month, d.day, running[0].number))
    assert days == [(12, 8, 0), (12, 15, 1), (12, 22, 2), (12, 29, 3)]


async def test_contests_run_from_the_game_calendars_first_day(at_start, contests):
    """Leaderboard contests ran all through December 2023 (12/04 Swann Energy, 12/07 Linguini & Remy, 12/08 Robin
    Hood's Gold, 12/09 Bruno ... next to the Passholder contest of 12/01). The rotation was counted from 2024-01-01 and
    clamped there, so the game's first month had no rotating contest. At every calendar start the client's contest
    list holds a rotating contest that is running now (start <= now < end, real time at the wire)."""
    c = at_start
    res = await c.call("get_current_leaderboard_challenges", pb.GetCurrentLeaderboardChallengesRequest(),
                       pb.GetCurrentLeaderboardChallengesResponse)
    now = int(time.time())
    passholder = lc.BY_KEY["PASSHOLDER"].def_id
    running = [d for d in res.leaderboard_challenges
               if d.definition_id in lc.BY_DEF and d.definition_id != passholder and d.start_time <= now < d.end_time]
    assert running, f"no rotating contest running at {datetime.fromtimestamp(lc._now(), UTC)} (game time)"


def test_contest_rotation_follows_the_december_2023_schedule():
    """ROTATION is the order of first appearance in the schedules from 2023-12-04 on (12/04 Elizabeth Swann Energy,
    12/07 Linguini & Remy Energy, 12/08 Robin Hood's Gold, 12/09 Bruno Energy): slot 0 is Monday 2023-12-04, so the
    game calendar (from 2023-12-01) meets the contests in that order. And a rotating contest runs at every hour of the
    calendar's first two months (three a week, three days each: no gap)."""
    day = 86400
    rotating = [lc.rotating_run(n) for n in range(-60, 60)]

    def started_on(d: int) -> str:
        t = int(datetime(2023, 12, d, 18, tzinfo=UTC).timestamp())
        return next(r.kind.key for r in rotating if r.start <= t < r.start + day)

    assert [started_on(d) for d in (4, 6, 8, 11)] == [
        "SWANN_ENERGY", "LINGUINI_ENERGY", "GOLD_CONTEST_DEFEAT_UNITS", "BRUNO_ENERGY"]
    gaps = [t for t in range(DEFAULT_EPOCH, DEFAULT_EPOCH + 62 * day, 3600) if not any(r.active(t) for r in rotating)]
    assert not gaps, f"no rotating contest at {len(gaps)} hours, first {datetime.fromtimestamp(gaps[0], UTC)}"
