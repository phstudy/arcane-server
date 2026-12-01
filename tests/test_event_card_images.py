"""An event's card art is the 2:1 cover texture and its group's header the square one, as the original sends them.
The client fits a 2:1 cover into the tall event card; a square texture there shows squeezed (Scrooge's Money Bin Heist
had the two swapped)."""

from __future__ import annotations

import functools
import json

import pytest

from arcane_server.config import PROJECT_ROOT, load_settings

pytestmark = pytest.mark.requires_client_data

EVENTS = sorted((PROJECT_ROOT / "content" / "events").glob("*.json"))


@functools.cache
def _textures(bundle: str) -> dict[str, tuple[int, int]]:
    unitypy = pytest.importorskip("UnityPy")
    env = unitypy.load(str(load_settings().assets_dir / bundle))
    out = {}
    for o in env.objects:
        if o.type.name == "Texture2D":
            t = o.read()
            out[t.m_Name.lower()] = (t.m_Width, t.m_Height)  # the client loads asset names case-insensitively
    return out


def _size(ref: str) -> tuple[int, int] | None:
    bundle, name = ref.split("/", 1)
    return _textures(bundle).get(name.lower())


def _images(doc) -> tuple[list[str], list[str]]:
    """(event card images, group header images) of one content/events file."""
    groups = [doc["event_group"]] if isinstance(doc.get("event_group"), dict) else list(doc.get("event_groups") or [])
    events = [e.get("event", e) for e in doc.get("events") or [] if isinstance(e, dict)]
    return ([e["image"] for e in events if e.get("image")], [g["image"] for g in groups if g.get("image")])


@pytest.mark.parametrize("path", EVENTS, ids=lambda p: p.stem)
def test_event_cards_use_the_cover_and_groups_the_square_header(path):
    cards, headers = _images(json.loads(path.read_text(encoding="utf-8")))
    for ref in cards:
        size = _size(ref)
        assert size is not None, f"{path.name}: card image {ref} is not in its bundle"
        assert size[0] == 2 * size[1], f"{path.name}: card image {ref} is {size}, not a 2:1 cover (a group header?)"
    for ref in headers:
        size = _size(ref)
        assert size is not None, f"{path.name}: group image {ref} is not in its bundle"
        assert size[0] == size[1], f"{path.name}: group image {ref} is {size}, not the square header (a card cover?)"
