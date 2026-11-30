"""The client model (tests/client_model.py) over every content battle the server builds from (content/battles/,
battle_bootstrap.TEMPLATES): every wave has a scene and spawn points, and the single-scene battles keep every wave in
their one scene. Raids with several scenes: tests/test_raid_environments.py."""

from __future__ import annotations

import pytest

from client_model import encounter_views, encounters, has_environment
from arcane_server import battle_bootstrap as bb


@pytest.mark.parametrize("name", [n for n in bb.TEMPLATES if bb.original_bootstrap(n).players])
def test_every_wave_of_a_content_battle_has_a_scene(name):
    bs = bb.original_bootstrap(name)
    views = encounter_views(bs)
    assert len(views) == len(encounters(bs)) >= 1
    for v in views:
        assert v.scene and v.spawn_points, f"{name}: wave {v.encounter + 1}"
    if not any(has_environment(bs, i) for i in range(1, len(bs.environments))):
        assert {v.scene for v in views} == {views[0].scene}
