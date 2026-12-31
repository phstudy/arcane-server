"""docs/hosting.md and docs/hosting-more.md are followed literally by people who never ran a server: every command, port, setting and link in them
must be one this version has."""

from __future__ import annotations

import re
from dataclasses import fields
from importlib.util import find_spec
from pathlib import Path

from arcane_server import local
from arcane_server.config import Toggles
from arcane_server.desktop import launcher, names

ROOT = Path(__file__).resolve().parents[1]
DOCS = ("README.md", "docs/hosting.md", "docs/hosting-more.md")
GUIDE = "".join((ROOT / d).read_text(encoding="utf-8") for d in DOCS[1:])


def _slug(heading: str) -> str:
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def test_the_commands_exist():
    modules = set(re.findall(r"python -m ([\w.]+)", GUIDE))
    tools = set(re.findall(r"python (tools/\S+\.py)", GUIDE))
    assert modules and tools
    assert [m for m in modules if find_spec(m) is None] == []
    assert [t for t in tools if not (ROOT / t).is_file()] == []


def test_the_ports_are_the_servers():
    assert {int(p) for p in re.findall(r"\b180\d\d\b", GUIDE)} == \
        {local.DEFAULT_PORT, local.DEFAULT_PORT + 1, launcher.DEFAULT_PORT + 2}


def test_the_settings_exist():
    toggles = {f"ARCANE_{f.name.upper()}" for f in fields(Toggles)}
    assert set(re.findall(r"ARCANE_[A-Z_]+", GUIDE)) - toggles == {"ARCANE_HOST"}


def test_the_links_lead_somewhere():
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in DOCS}
    anchors = {name: {_slug(h) for h in re.findall(r"^#+ (.+)$", t, re.M)} for name, t in texts.items()}
    for name, text in texts.items():
        for target, anchor in re.findall(r"\]\((?!https?:)([^)#]*)#?([^)]*)\)", text):
            path = (ROOT / name).parent.joinpath(target).resolve() if target else ROOT / name
            assert path.exists(), (name, target)
            rel = path.relative_to(ROOT).as_posix()
            assert not anchor or rel not in anchors or anchor in anchors[rel], (name, target, anchor)
    assert "(docs/hosting.md)" in texts["README.md"]


def test_the_mac_command_starts_the_app():
    spec = (ROOT / "packaging" / "arcane-play.spec").read_text(encoding="utf-8")
    assert "name=MACOS_APP" in spec and "name=APP_NAME" in spec
    assert f'"/Applications/{names.DISPLAY_NAME}.app/Contents/MacOS/{names.APP_NAME}" --console' in GUIDE


def test_the_friends_page_has_what_the_guide_names():
    page = (ROOT / "src/arcane_server/desktop/friends.html").read_text(encoding="utf-8")
    window = (ROOT / "src/arcane_server/desktop/window.py").read_text(encoding="utf-8")
    for words in ("Let friends join", "Friends anywhere", "Scan QR code"):
        assert f"**{words}**" in GUIDE and words in page
    assert "button **Play with friends**" in GUIDE and 'text="Play with friends"' in window
    assert "page.start(port + 2)" in (ROOT / "src/arcane_server/desktop/launcher.py").read_text(encoding="utf-8")
