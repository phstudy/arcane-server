"""GET /web/release: the content pins of the release the server serves (content/clients/<name>.json), which the web
client checks the player's imported content set against. The release file is their one owner: the answer is read
from it, never copied."""

from __future__ import annotations

import json

from arcane_server.app import GAME


async def test_the_release_pins_are_the_release_files(server, settings):
    r = await server.get("/web/release")
    assert r.status == 200
    assert r.headers["Cache-Control"] == "no-cache"  # a rebuilt localization is seen at once
    got = await r.json()
    pinned = json.loads(settings.client_release_json.read_text(encoding="utf-8"))
    assert got == {
        "release": settings.client_release_json.stem,
        "metadata_sha256": pinned["metadata_sha256"],
        "gamedata_sha256": pinned["gamedata_sha256"],
        "gamedata_json_sha256": pinned["gamedata_json_sha256"],
        "localization_sha256": pinned["localization_sha256"],
    }
    assert got["release"] == server.server.app[GAME].content.release.name
