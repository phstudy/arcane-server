# ruff: noqa: F811  (the `member` fixture is imported from test_raids)
"""The raid complete cinematic before a raid's reward chest, as the client decides it (tests/client_model.py
raid_reward_cinematic): it plays only when the pending reward names both a scene and a cinematic. One rule for every
raid: the reward plays the raid battle's own exit cinematic (exitCinematicOverride, what the client plays when the
final boss falls in a battle) in the scene of the battle's last phase, on every tier; a raid whose battles have none
(Titans) goes straight to the chest. This is what the game did for Ursula (its exit cinematic,
cin_raid_ursula_big_defeat, headed "RAID COMPLETE: RAID HEROIC TIER", right before the chest)."""

from __future__ import annotations

import pytest

from client_model import raid_reward_cinematic, raid_reward_texts
from arcane_server.handlers import clubs, raids
from arcane_server.proto import serverproto_pb2 as pb
from test_raids import USER_ID, _game, member  # noqa: F401

EXPECTED = {
    raids.URSULA: ("env_ursula_battle/env_ursula_battle", "cin_raid_ursula_big_defeat/raid_ursula_big_defeat"),
    raids.JAFAR: ("env_jafar_phase_3/env_jafar_phase_3", "cin_exit_cinematic_jafar_genie/exit_cinematic_jafar_genie"),
    raids.TITANS: None,
}


def _battle_exit(game, info, tier) -> tuple[str, str] | None:
    """(the last phase's scene, the exit cinematic) of the raid's battles of `tier` as served."""
    exits = set()
    for bi in raids.battle_indices(info):
        bs = raids.template_for(game.gamedata, info.id, tier, bi).bootstrap
        if bs.exit_cinematic_override:
            exits.add((bs.environments[-1].prefabs[0], bs.exit_cinematic_override))
    assert len(exits) <= 1
    return next(iter(exits), None)


async def test_every_raid_reward_plays_its_battles_exit_cinematic(member, server):
    game = _game(server)
    assert set(EXPECTED) == set(raids.RAIDS)
    bundles = game.content.bundle_sizes
    for raid_id, info in raids.RAIDS.items():
        for tier in range(info.tiers):
            rid = f"test-cinematic-{raid_id}-{tier}"
            clubs.kv_put_json(game, USER_ID, "raid_rewards", [{"id": rid, "raid": raid_id, "tier": tier}])
            (reward,) = (await member.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(),
                                           pb.GetPendingRewardsResponse)).pending_rewards
            plays = raid_reward_cinematic(reward)
            assert plays == EXPECTED[raid_id] == _battle_exit(game, info, tier), (raid_id, tier)
            if plays:
                assert all(p.split("/", 1)[0] in bundles for p in plays)


def test_the_genie_jafar_defeat_bundle_is_the_battle_exit_cinematic_renamed(settings):
    """cin_raid_genie_jafar_defeat (built 2024-02, sent by no known battle) is cin_exit_cinematic_jafar_genie
    under Ursula's naming: the same timeline clip and the same scene layout, only the root's name differs. So
    playing the battle's exit cinematic shows exactly what that bundle would."""
    UnityPy = pytest.importorskip("UnityPy")

    def parts(bundle):
        env = UnityPy.load(str(settings.content_dir / "assets" / bundle))
        clips = [o.get_raw_data() for o in env.objects if o.type.name == "AnimationClip"]
        places = sorted((round(p.x, 3), round(p.y, 3), round(p.z, 3)) for o in env.objects
                        if o.type.name == "Transform" for p in [o.read().m_LocalPosition])
        return clips, places

    assert parts("cin_raid_genie_jafar_defeat") == parts("cin_exit_cinematic_jafar_genie")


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
