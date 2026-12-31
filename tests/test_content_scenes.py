"""Every battle scene / cinematic a content event names (content/events/<name>.json "battle_environment",
"boss_cinematic", "intro_cinematic", per event or per tier), and Summoner Showdown's arena, is "<bundle>/<asset>" with that asset inside that bundle of
the content set: the startup check (handlers/events._Checker.assets) only sees bundle names, and a wrong scene name
inside a right bundle (env_river_styx holds env_river_sticks) leaves the battle without a battleground."""

from __future__ import annotations


import json
import struct

import pytest

from arcane_server.config import load_settings
from arcane_server.event_rosters import CONTENT_EVENTS_DIR, content_event_docs
from arcane_server.handlers.summoner_showdown import BATTLE_SCENE

UnityPy = pytest.importorskip("UnityPy")
KEYS = ("battle_environment", "boss_cinematic", "intro_cinematic")


def _specs() -> list[dict]:
    """The events of every content/events file, and the scenes catalog.json gives its own events."""
    scenes = json.loads((CONTENT_EVENTS_DIR / "catalog.json").read_text(encoding="utf-8"))["scenes"]
    return [spec for _, doc in content_event_docs() for spec in doc["events"]] + [{"tiers": [], **s} for s in scenes]


def _refs() -> set[str]:
    out = {BATTLE_SCENE}
    for spec in _specs():
        out |= {spec[k] for k in KEYS if spec.get(k)}
        out |= {t[k] for t in spec["tiers"] for k in KEYS if t.get(k)}
    return out


@pytest.mark.parametrize("ref", sorted(_refs()))
def test_scene_asset_is_in_its_bundle(ref):
    bundle, name = ref.split("/", 1)
    path = load_settings().assets_dir / bundle
    if not path.exists():
        pytest.skip("content set not present")
    env = UnityPy.load(str(path))
    container = next(o for o in env.objects if o.type.name == "AssetBundle").read().m_Container
    names = {k.rsplit("/", 1)[-1].rsplit(".", 1)[0] for k, _ in container}
    assert name in names, f"{ref}: the bundle holds {sorted(names)[:4]}"


def _scenes_with_an_intro() -> list[tuple[str, str]]:
    out = set()
    for spec in _specs():
        for t in (spec, *spec["tiers"]):
            scene = t.get("battle_environment") or spec.get("battle_environment")
            if scene and t.get("intro_cinematic"):
                out.add((scene, t["intro_cinematic"]))
    return sorted(out)


@pytest.mark.parametrize("scene, intro", _scenes_with_an_intro())
def test_event_names_no_intro_its_scene_already_has(scene, intro):
    """A scene may carry its own intro (BattleEnvironment's intro reference) and plays it unasked. Naming the same one
    for the event adds a second copy that never plays: its cards stay on the floor for the whole battle."""
    assets = load_settings().assets_dir
    if not (assets / scene.split("/")[0]).exists():
        pytest.skip("content set not present")
    own = set()
    for o in UnityPy.load(str(assets / scene.split("/")[0])).objects:
        if o.type.name == "MonoBehaviour" and o.read(check_read=False).m_Script.read().m_ClassName == "BattleEnvironment":
            # after the 32-byte MonoBehaviour header (empty name): file, path of the camera, the animator, the intro
            file_id = struct.unpack_from("<i", o.get_raw_data(), 32 + 2 * 12)[0]
            if file_id > 0:
                own.add(o.assets_file.externals[file_id - 1].path.rsplit("/", 1)[-1].lower())
    named = {c.lower() for c in UnityPy.load(str(assets / intro.split("/")[0])).cabs}
    assert not own & named, f"{scene} plays {intro} by itself: remove intro_cinematic from this event"
