"""GET /web/content: the imported content set read by the browser client on this computer (Settings.local_web_content,
web_content.py), so the desktop program's game opens without importing the set into the browser again. Only this
computer's own browser gets it: a forwarded request (tunnel, reverse proxy), another site's name in Host, or a server
without the setting answers as none is served (the index 204, a file 404)."""

from __future__ import annotations

import dataclasses

import pytest

from arcane_server import web_content
from arcane_server.app import GAME, create_app
from arcane_server.config import settings_problems
from arcane_server.content import sha256_file

LOCAL = {"Host": "localhost:18080"}


@pytest.fixture
async def local_server(aiohttp_client, settings):
    return await aiohttp_client(create_app(dataclasses.replace(settings, local_web_content=True, host="127.0.0.1")))


async def test_the_index_names_the_served_sets_pinned_files_with_their_hashes(local_server, settings):
    r = await local_server.get("/web/content", headers=LOCAL)
    assert r.status == 200 and r.headers["Cache-Control"] == "no-cache"
    got = await r.json()
    content = local_server.server.app[GAME].content
    assert got["release"] == content.release.name
    assert "localization/Loc_English.txt" in got["sha256"]
    # every hash is the served file's own (the client checks them against the release pins on connect)
    for path, sha in got["sha256"].items():
        assert sha256_file(settings.content_dir / path) == sha, path


async def test_the_files_are_the_sets_own(local_server, settings):
    content = local_server.server.app[GAME].content
    bundle = next(iter(content.bundle_sizes))
    for path in ("asset_bundle_metadata.json", "gamedata/gamedata-static.bin", "localization/Loc_English.txt",
                 f"assets/{bundle}"):
        r = await local_server.get(f"/web/content/{path}", headers=LOCAL)
        assert r.status == 200, path
        assert await r.read() == (settings.content_dir / path).read_bytes(), path


@pytest.mark.parametrize("path", ["assets/not-a-bundle", "assets/.crc_cache.json", "localization/Loc_Klingon.txt",
                                  "gamedata", "pyproject.toml"])
async def test_nothing_else_is_served(local_server, path):
    assert (await local_server.get(f"/web/content/{path}", headers=LOCAL)).status == 404


@pytest.mark.parametrize("path", ["assets/../../../pyproject.toml", "../pyproject.toml", "assets/", "assets/a/b",
                                  "localization/../gamedata/gamedata-static.bin", "localization/Loc_English.txt/x"])
def test_a_path_outside_the_set_is_never_a_file(local_server, path):
    """Paths a client may send unnormalized (the HTTP client used here normalizes dot segments itself)."""
    assert web_content.file_for(local_server.server.app[GAME].content, path) is None


@pytest.mark.parametrize("headers", [
    {"Host": "localhost:18080", "X-Forwarded-For": "203.0.113.9"},  # a reverse proxy on this computer
    {"Host": "localhost:18080", "Forwarded": "for=203.0.113.9"},
    {"Host": "localhost:18080", "CF-Connecting-IP": "203.0.113.9"},  # a tunnel
    {"Host": "game.example.org"},  # a proxy keeping the public name, or a page of another site resolving to 127.0.0.1
    {"Host": "192.168.1.20:18080"},
])
async def test_only_this_computers_own_browser_gets_it(local_server, headers):
    assert (await local_server.get("/web/content", headers=headers)).status == 204  # as without the setting
    assert (await local_server.get("/web/content/asset_bundle_metadata.json", headers=headers)).status == 404


async def test_a_loopback_address_by_number_is_this_computer(local_server):
    assert (await local_server.get("/web/content", headers={"Host": "127.0.0.1:18080"})).status == 200
    assert (await local_server.get("/web/content", headers={"Host": "[::1]:18080"})).status == 200


async def test_off_unless_set(server):
    # the index answers "none" (204: a browser logs a 404 as a failed load), the files are not there
    assert (await server.get("/web/content", headers=LOCAL)).status == 204
    assert (await server.get("/web/content/asset_bundle_metadata.json", headers=LOCAL)).status == 404


def test_a_server_other_devices_reach_still_hands_it_to_this_computer_only(settings):
    """Arcane Play with friends let in listens on every interface: its own browser goes on reading the set, a device
    that comes in from the network gets nothing, whatever name it asks for."""
    from aiohttp.test_utils import make_mocked_request

    assert not any("ARCANE_LOCAL_WEB_CONTENT" in p for p in settings_problems(
        dataclasses.replace(settings, local_web_content=True, host="0.0.0.0")))

    def asks(peer: str) -> bool:
        class Transport:
            def get_extra_info(self, name, default=None):
                return (peer, 50000) if name == "peername" else default

        return web_content.from_this_computer(make_mocked_request("GET", "/web/content", headers=LOCAL,
                                                                  transport=Transport()))

    assert asks("127.0.0.1") and asks("::1")
    assert not asks("192.168.1.30") and not asks("203.0.113.9") and not asks("fe80::1")
