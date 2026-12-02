# ruff: noqa: F811  (the `member` fixture is imported from test_raids)
"""Raid reward chests expire raidConstants.raidRewardDurationDays (30) game days after the raid was won. The client
shows no expiry (PendingRaidReward has no time field; RaidConstants.get_RaidRewardDurationDays has no caller in the
v29 client): an expired chest is simply no longer among the pending rewards, and claiming it fails."""

from __future__ import annotations

from arcane_server import clock
from arcane_server.handlers import clubs, raids
from arcane_server.proto import serverproto_pb2 as pb
from test_raids import CLUB_ID, USER_ID, _game, member  # noqa: F401

DAY = 86400


async def _pending(member) -> list[str]:
    res = await member.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(), pb.GetPendingRewardsResponse)
    return [r.id for r in res.pending_rewards]


async def test_the_duration_is_gamedatas():
    from test_raids import _gd

    assert _gd().single("raidConstants")["raidRewardDurationDays"] == 30


async def test_a_won_raid_chest_lasts_30_game_days(member, server):
    game = _game(server)
    now = clock.now()
    raids.record_win(game, CLUB_ID, raids.RAIDS[raids.URSULA], 0, USER_ID, now)
    (rec,) = clubs.kv_get_json(game, USER_ID, "raid_rewards", [])
    assert rec["granted"] == now
    assert await _pending(member) == [rec["id"]]
    clubs.kv_put_json(game, USER_ID, "raid_rewards", [
        {"id": "fresh", "raid": raids.URSULA, "tier": 0, "granted": now - 30 * DAY + 60},
        {"id": "old", "raid": raids.URSULA, "tier": 0, "granted": now - 30 * DAY},
    ])
    assert await _pending(member) == ["fresh"]
    assert [r["id"] for r in clubs.kv_get_json(game, USER_ID, "raid_rewards", [])] == ["fresh"]
    env = await member.call_raw("claim_pending_raid_reward", pb.ClaimRewardRequest(reward_id="old"))
    assert env.response_code == pb.NOT_FOUND


async def test_an_expired_chest_cannot_be_claimed(member, server):
    game = _game(server)
    clubs.kv_put_json(game, USER_ID, "raid_rewards", [
        {"id": "old", "raid": raids.TITANS, "tier": 0, "granted": clock.now() - 31 * DAY}])
    env = await member.call_raw("claim_pending_raid_reward", pb.ClaimRewardRequest(reward_id="old"))
    assert env.response_code == pb.NOT_FOUND


async def test_a_chest_from_before_expiry_was_kept_starts_its_30_days_now(member, server):
    """Chests stored before chests expired have no grant time: they count from the first time they are listed."""
    game = _game(server)
    now = clock.now()
    clubs.kv_put_json(game, USER_ID, "raid_rewards", [{"id": "legacy", "raid": raids.JAFAR, "tier": 1}])
    assert await _pending(member) == ["legacy"]
    (rec,) = clubs.kv_get_json(game, USER_ID, "raid_rewards", [])
    assert now <= rec["granted"] <= clock.now()
