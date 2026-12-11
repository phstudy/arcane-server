"""The imported content set read by the browser client on this computer (Settings.local_web_content), so the desktop
program's game opens without importing the set into the browser a second time.

    GET /web/content          {"release": name, "sha256": {path: sha256}}: the set's pinned files as served
    GET /web/content/{path}   one file of the set, by its path in the set (the web client's content layout:
                              asset_bundle_metadata.json, assets/<bundle>, gamedata/gamedata-static.bin|.json,
                              localization/Loc_<Language>.txt)

The set is the player's own copy (imported by the desktop program's setup or import-client) and is never handed to
anyone else: the setting needs a loopback ARCANE_HOST (config.settings_problems), and each request must come from this
computer's own browser: a loopback address, a loopback name in Host (a page of another site that resolves its name to
127.0.0.1 sends its own), and no proxy's forwarding headers (a tunnel or reverse proxy in front of a loopback server
connects from 127.0.0.1 on behalf of someone else). Anything else gets what a server without the setting answers: the
index 204 No Content (no set served: the browser client asks every server, and a 404 is logged as a failed load in the
browser's console), a file 404.

Only the files a client reads are served: the bundles of the release's list, the gamedata, and the languages the set
has as the release pins them (Content.languages; the others show in English, as the server serves them), so the hashes
are the release's pins, which startup proved the files match (Content.problems)."""

from __future__ import annotations

import ipaddress
import re
from typing import TYPE_CHECKING

from aiohttp import web

from arcane_server import bundle_http

if TYPE_CHECKING:
    from pathlib import Path

    from arcane_server.config import Settings
    from arcane_server.content import Content
    from arcane_server.game import Game

INDEX_PATH = "/web/content"
GAME: web.AppKey["Game"] = web.AppKey("web_content_game")
# headers a proxy or tunnel adds for the client it forwards
FORWARDING_HEADERS = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "CF-Connecting-IP",
                      "True-Client-IP")
_LOC = re.compile(r"localization/Loc_([A-Za-z]+)\.txt")


def setup(app: web.Application, settings: Settings, game: Game) -> None:
    """Register the routes: the files when Settings.local_web_content is on (config.settings_problems: loopback host
    only); the index always (204 without the setting)."""
    if not settings.local_web_content:
        app.router.add_get(INDEX_PATH, http_none)
        return
    app[GAME] = game
    app.router.add_get(INDEX_PATH, http_index)
    app.router.add_get(INDEX_PATH + "/{path:.+}", http_file)


def from_this_computer(request: web.BaseRequest) -> bool:
    """A request of this computer's own browser, not one forwarded by a proxy or made under another site's name."""
    if any(h in request.headers for h in FORWARDING_HEADERS):
        return False
    try:
        if not ipaddress.ip_address(request.remote or "").is_loopback:
            return False
    except ValueError:
        return False
    host = (request.url.host or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def served_hashes(content: Content) -> dict[str, str]:
    """The sha256 of every pinned file served, by its path in the set (the release's pins: startup proved them)."""
    r = content.release
    out = {"asset_bundle_metadata.json": r.metadata_sha256, "gamedata/gamedata-static.bin": r.gamedata_sha256,
           "gamedata/gamedata-static.json": r.gamedata_json_sha256}
    out.update({f"localization/Loc_{lang}.txt": r.localization_sha256[lang] for lang in sorted(content.languages)})
    return out


def file_for(content: Content, path: str) -> tuple[Path, int, int] | Path | None:
    """The served file at a path in the set (a bundle: its span, bundle_store.py); None for anything not served."""
    if path == "asset_bundle_metadata.json":
        return content.asset_metadata_json
    if path == "gamedata/gamedata-static.bin":
        return content.gamedata_file
    if path == "gamedata/gamedata-static.json":
        return content.gamedata_json
    if m := _LOC.fullmatch(path):
        return content.localization_dir / f"Loc_{m[1]}.txt" if m[1] in content.languages else None
    if path.startswith("assets/"):
        return content.bundle_span(path.removeprefix("assets/"))  # only the release's list: no other name
    return None


def _local(request: web.Request) -> None:
    if not from_this_computer(request):
        raise web.HTTPNotFound()


async def http_none(_: web.Request) -> web.Response:
    """No set served (to this requester): the same answer with or without the setting."""
    return web.Response(status=204, headers={"Cache-Control": "no-cache"})


async def http_index(request: web.Request) -> web.Response:
    if not from_this_computer(request):
        return await http_none(request)
    content = request.app[GAME].content
    return web.json_response({"release": content.release.name, "sha256": served_hashes(content)},
                             headers={"Cache-Control": "no-cache"})


async def http_file(request: web.Request) -> web.StreamResponse:
    _local(request)
    found = file_for(request.app[GAME].content, request.match_info["path"])
    # no-cache: revalidated (ETag / Last-Modified), so a set imported again is read at once
    headers = {"Cache-Control": "no-cache"}
    if isinstance(found, tuple):
        return bundle_http.bundle_response(found, headers=headers)
    if found is None or not found.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(found, headers=headers)
