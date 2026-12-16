"""Server-played members' raid damage counts toward the club's raid milestones (raids.member_damage), as a player's
battle does: each member's raid XP is its whole attempt damage at the tier's divisor."""

from __future__ import annotations

import copy
import random

import pytest
from test_raids import CLUB_ID, USER_ID, _game, member  # noqa: F401

from arcane_server.handlers import clubs, raid_milestones, raids

pytestmark = pytest.mark.requires_client_data

CLUB = CLUB_ID
CASES = [(rid, tier) for rid, info in raids.RAIDS.items() for tier in range(info.tiers)]


def _points(game, info) -> int:
    return raid_milestones.club_state(game, CLUB, info, raid_milestones.season_of(raids.now_s())[0])["points"]


def _reset_points(game, info) -> None:
    clubs.kv_put_json(game, CLUB, f"raid_ms:{info.id}:{raid_milestones.season_of(raids.now_s())[0]}", {})


@pytest.mark.parametrize(("raid_id", "tier"), CASES, ids=[f"{raids.RAIDS[r].key}-{t + 1}" for r, t in CASES])
async def test_members_raid_xp_reaches_the_club_total(member, server, raid_id, tier):  # noqa: F811
    """Every raid and tier: what the members take off the bosses over the attempt shows up as club raid XP, about the
    damage at the tier's divisor (each member's total floored once), the same whether the raid is looked at once at
    the end or every hour."""
    game, info = _game(server), raids.RAIDS[raid_id]
    now = raids.now_s()
    raids.start_in_progress(game, CLUB, info, tier, now, 1.0, 0)
    start = raids.load_state(game, CLUB, info.id)
    end = start["end"] - 1
    members = clubs.server_played_members(game, CLUB)
    assert members
    totals = []
    for step in (end - now, 3600):
        _reset_points(game, info)
        st = copy.deepcopy(start)
        for t in range(now + step, end + step, step):
            raids._tick(game, CLUB, info, st, min(t, end))
        damage = sum(int(st["damage"].get(pid, 0)) for pid in members)
        assert damage > 0 and st["state"] == start["state"]
        totals.append((_points(game, info), damage))
    (once, dmg_once), (hourly, dmg_hourly) = totals
    for points, damage in totals:
        divisor = info.xp_divisors[tier]
        assert damage // divisor - len(members) <= points <= damage // divisor, (points, damage)
    assert abs(once - hourly) <= len(members) + abs(dmg_once - dmg_hourly) // info.xp_divisors[tier] + 1
    st = raid_milestones.club_state(game, CLUB, info, raid_milestones.season_of(now)[0])
    assert sum(st["members"].values()) == st["points"]


async def test_member_damage_credits_only_what_it_adds(member, server):  # noqa: F811
    """Ticks that add nothing credit nothing; a later tick adds only the XP its damage completes."""
    game, info = _game(server), raids.RAIDS[raids.URSULA]
    now = raids.now_s()
    raids.start_in_progress(game, CLUB, info, 0, now, 1.0, 0)
    st = raids.load_state(game, CLUB, info.id)
    _reset_points(game, info)
    raids.member_damage(game, CLUB, info, st, 0.0, random.Random(1), now)
    assert _points(game, info) == 0
    raids.member_damage(game, CLUB, info, st, 0.1, random.Random(1), now)
    first = _points(game, info)
    raids.member_damage(game, CLUB, info, st, 0.1, random.Random(2), now)
    members = [p for p in clubs.server_played_members(game, CLUB)]
    expect = sum(info.xp_earned(0, int(st["damage"].get(p, 0))) for p in members)
    assert 0 < first < _points(game, info) == expect


async def test_battle_end_shows_the_club_total_with_the_members_xp(member, server):  # noqa: F811
    """raid_battle_end plays the members' damage since the last look before it answers: its milestone_status carries
    their raid XP with the player's own."""
    from test_raids import _battle, _fund, _start, _train_squad

    game = _game(server)
    _train_squad(member, game, rarity=6, gear_tier=6)
    _fund(game, CLUB, raids.TITANS, 0)
    s = await _start(member, raids.TITANS, 0)
    _reset_points(game, raids.RAIDS[raids.TITANS])
    st = raids.load_state(game, CLUB, raids.TITANS)
    st["last_tick"] = st["start"] - 6 * 3600  # the members have been at it for six hours
    raids.save_state(game, CLUB, raids.TITANS, st)
    end = await _battle(member, game, raids.TITANS, 0, s.attempt_id, 0, kill=False)
    members = clubs.server_played_members(game, CLUB)
    club = raid_milestones.club_state(game, CLUB, raids.RAIDS[raids.TITANS], raid_milestones.season_of(raids.now_s())[0])
    assert sum(club["members"].get(p, 0) for p in members) > 0
    assert end.milestone_status.club_points == club["points"] == end.earned_milestone_xp + sum(
        club["members"].get(p, 0) for p in members)
