"""Raid battles with several scenes (Ursula's 4 phases, Genie Jafar's 3), checked with the client model
(tests/client_model.py): whatever phases are still alive when a battle starts, the client shows every phase in the
scene the content battle shows it in, with that scene's spawn points.

The client swaps the scene for encounter i only when environments[i] has a map field (an empty one is enough): a later
scene sent without it kept Big Ursula in the phase-3 lair, her tentacles out of reach."""

from __future__ import annotations

from itertools import combinations

import pytest

from client_model import encounter_views, has_environment
from arcane_server.handlers import raids
from arcane_server.proto import serverproto_pb2 as pb
from test_raids import CLUB_ID, USER_ID, _fund, _game, _refresh, _squad, _start, _train_squad, member  # noqa: F401  (fixture)

pytestmark = pytest.mark.requires_client_data
B = pb.BattleLib_Bootstrap
MULTI_SCENE = sorted(k for k, t in raids.templates().items() if len(t.bootstrap.environments) > 1)
RAID_IDS = sorted({k[0] for k in MULTI_SCENE})


def _ids(k) -> str:
    return raids.RAIDS[k if isinstance(k, int) else k[0]].content


def _content_views(raid_id: int):
    (key,) = [k for k in MULTI_SCENE if k[0] == raid_id]
    return encounter_views(raids.templates()[key].bootstrap)


def test_both_multi_scene_raids_are_covered():
    """The content battles themselves, through the model: Ursula's first two phases share the entrance."""
    assert RAID_IDS == sorted([raids.URSULA, raids.JAFAR])
    assert [v.scene for v in _content_views(raids.URSULA)] == [(f"env_ursula_{s}/env_ursula_{s}",) for s in (
        "lair_entrance", "lair_entrance", "lair", "battle")]
    assert [v.scene for v in _content_views(raids.JAFAR)] == [(f"env_jafar_phase_{n}/env_jafar_phase_{n}",) for n in (
        1, 2, 3)]


@pytest.mark.parametrize("raid_id", RAID_IDS, ids=_ids)
async def test_every_starting_phase_shows_the_content_scenes(member, server, raid_id):  # noqa: F811
    """raid_battle_start as the client gets it: fresh, then with each earlier phase dead (a battle that starts mid-raid
    and crosses the later phases). The client model shows each phase in the content's scene, on its spawn points."""
    game = _game(server)
    club = CLUB_ID
    _train_squad(member, game, rarity=3, gear_tier=3)
    _fund(game, club, raid_id, 0)
    status = await _start(member, raid_id, 0)
    expected = _content_views(raid_id)
    phases = sorted({e["enc"] for e in raids.load_state(game, club, raid_id)["enemies"]}, key=int)
    assert len(phases) == len(expected)
    shown, placed = {}, {}  # starting phase -> the scene of each phase fought / its spawn points are the content's
    for first in range(len(phases)):
        st = raids.load_state(game, club, raid_id)
        for e in st["enemies"]:
            e["hp"] = 0.0 if int(e["enc"]) < first else 1.0
        raids.save_state(game, club, raid_id, st)
        _refresh(game, USER_ID, raid_id)
        units, spells = await _squad(member, game)
        start = await member.call("raid_battle_start", pb.RaidBattleStartRequest(
            raid=pb.RaidIdentifier(raid_id=raid_id, tier_index=0), units=units, spells=spells,
            attempt_id=status.attempt_id), pb.RaidBattleStartResponse)
        views = encounter_views(B.FromString(start.bootstrap_bytes))
        shown[f"from phase {first + 1}"] = [v.scene[0] for v in views]
        placed[f"from phase {first + 1}"] = [v.spawn_points == c.spawn_points for v, c in zip(views, expected[first:])]
        await member.call("raid_battle_quit", pb.RaidBattleQuitRequest(attempt_id=status.attempt_id),
                          pb.RaidBattleQuitResponse)
    assert shown == {f"from phase {first + 1}": [v.scene[0] for v in expected[first:]] for first in range(len(phases))}
    assert placed == {f"from phase {first + 1}": [True] * (len(phases) - first) for first in range(len(phases))}


@pytest.mark.parametrize("key", MULTI_SCENE, ids=_ids)
def test_every_kept_phase_combination_has_the_content_shape(key):
    """_keep_environments for any subset of phases: the model's scenes equal the content's, and the environments have
    the content's shape: a later scene carries an empty map, a 'same scene as before' entry is empty."""
    content_bs = raids.templates()[key].bootstrap
    before = encounter_views(content_bs)
    n = len(before)
    for size in range(1, n + 1):
        for kept in combinations(range(n), size):
            bs = B()
            bs.CopyFrom(content_bs)
            raids._keep_environments(bs, [str(i) for i in kept])
            assert [(v.scene, v.spawn_points) for v in encounter_views(bs)] == \
                [(before[i].scene, before[i].spawn_points) for i in kept], f"kept {kept}"
            assert bs.environment == bs.environments[0]
            for new in range(1, size):
                env = bs.environments[new]
                if has_environment(bs, new):
                    assert env.map == B.Map() and env.prefabs, f"kept {kept}: phase {kept[new] + 1}"
                else:
                    assert env == B.Environment(), f"kept {kept}: phase {kept[new] + 1}"
            if kept == tuple(range(n)):
                assert bs.environments == content_bs.environments
