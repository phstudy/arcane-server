# ruff: noqa: F811  (the `member` fixture is imported from test_raids)
"""The raid complete cinematic before a raid's reward chest, as the client decides it (tests/client_model.py
raid_reward_cinematic): it plays only when the pending reward names both a scene and a cinematic. Every raid with a
defeat cinematic in the client plays it on every tier, in its last phase's scene; the Titans raid has none."""

from __future__ import annotations

from client_model import raid_reward_cinematic, raid_reward_texts
from arcane_server.handlers import clubs, raids
from arcane_server.proto import serverproto_pb2 as pb
from test_raids import USER_ID, _game, member  # noqa: F401

EXPECTED = {
    raids.URSULA: ("env_ursula_battle/env_ursula_battle", "cin_raid_ursula_big_defeat/raid_ursula_big_defeat"),
    raids.JAFAR: ("env_jafar_phase_3/env_jafar_phase_3", "cin_raid_genie_jafar_defeat/raid_genie_jafar_defeat"),
    raids.TITANS: None,
}


async def test_every_raid_reward_plays_its_defeat_cinematic(member, server):
    game = _game(server)
    assert set(EXPECTED) == set(raids.RAIDS)
    bundles = game.content.bundle_sizes
    defeat_bundles = {b for b in bundles if b.startswith("cin_raid_") and b.endswith("_defeat")
                      and "_special_" not in b}
    sent = set()
    for raid_id, info in raids.RAIDS.items():
        for tier in range(info.tiers):
            rid = f"test-cinematic-{raid_id}-{tier}"
            clubs.kv_put_json(game, USER_ID, "raid_rewards", [{"id": rid, "raid": raid_id, "tier": tier}])
            (reward,) = (await member.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(),
                                           pb.GetPendingRewardsResponse)).pending_rewards
            plays = raid_reward_cinematic(reward)
            assert plays == EXPECTED[raid_id], (raid_id, tier)
            if plays:
                assert all(p.split("/", 1)[0] in bundles for p in plays)
                sent.add(plays[1].split("/", 1)[0])
    assert sent == defeat_bundles  # every defeat cinematic the client has is played by its raid


async def test_the_chest_screen_reads_raid_complete_and_the_tier(member, server):
    """As the original's chest screen after a raid (a 2020 video of a heroic raid's end): banner "RAID COMPLETE!", the
    tier and "DIFFICULTY: TIER n" on the left."""
    from test_raids import _english

    game = _game(server)
    loc = dict(ln.split("|", 1) for ln in _english().read_text(encoding="utf-8").splitlines() if "|" in ln)
    for raid_id, info in raids.RAIDS.items():
        for tier in range(info.tiers):
            clubs.kv_put_json(game, USER_ID, "raid_rewards", [{"id": f"t-{raid_id}-{tier}", "raid": raid_id, "tier": tier}])
            (reward,) = (await member.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(),
                                           pb.GetPendingRewardsResponse)).pending_rewards
            want = "HEROIC TIER" if tier == info.tiers - 1 else f"TIER {tier + 1}"
            assert raid_reward_texts(reward, loc) == ("RAID COMPLETE!", want, f"DIFFICULTY: TIER {tier + 1}"), (
                raid_id, tier)
