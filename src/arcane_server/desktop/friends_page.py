"""Arcane Play's "Let friends join" switch: a page in the player's own browser (friends.html).

Off, the two servers listen on this computer only. On, they listen for other devices too, and the page shows the
addresses friends use, each with the QR code the Multiplayer app scans. The choice is kept in the app data folder
(settings.json); the launcher restarts both servers when it changes.

    GET  /                  the page
    GET  /state             the switch, whether the servers are up, the addresses
    POST /switch            {"on": true | false}
    GET  /qr/<kind>.png     the QR code of the address of that kind

An ARCANE_HOST given from outside decides instead: the page then shows the state and the switch is locked."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping
from pathlib import Path

from aiohttp import web

from arcane_server.config import LOOPBACK_HOSTS
from arcane_server.desktop.local_only import only_this_computer
from arcane_server.desktop.names import play_url
from arcane_server.desktop.reach import Address, addresses
from arcane_server.join import deep_link, qr_png

PAGE = Path(__file__).with_name("friends.html")
KEY = "friends"
NO_STORE = {"Cache-Control": "no-store"}


class Friends:
    """Whether other devices may connect."""

    def __init__(self, path: Path, environ: Mapping[str, str]) -> None:
        self.path = path
        host = environ.get("ARCANE_HOST", "").strip()
        self.locked = bool(host)
        self.on = host not in LOOPBACK_HOSTS if self.locked else self._read().get(KEY) is True
        self.ready = False  # the servers are up (the launcher says)
        self.changed = asyncio.Event()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def switch(self, on: bool) -> None:
        if self.locked:
            raise ValueError("ARCANE_HOST is set outside Arcane Play: remove it to use this switch")
        if on == self.on:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".part")
        tmp.write_text(json.dumps({**self._read(), KEY: on}) + "\n", encoding="utf-8")
        tmp.replace(self.path)
        self.on, self.ready = on, False
        self.changed.set()

    def server_settings(self) -> dict[str, str]:
        """The servers' settings for the choice, on top of the environment. This computer's own browser goes on reading
        the content set from the server (web_content.py hands it to nobody else), so the host can play here too."""
        if self.locked or not self.on:
            return {}
        return {"ARCANE_HOST": "0.0.0.0", "ARCANE_LOCAL_WEB_CONTENT": "1"}


class FriendsServer:
    def __init__(self, friends: Friends, game_port: int, addresses: Callable[[], list[Address]] = addresses) -> None:
        self.friends = friends
        self.game_port = game_port
        self.addresses = addresses
        self.port = 0
        self.app = web.Application(middlewares=[only_this_computer(lambda: self.port)])
        self.app.router.add_get("/", self._page)
        self.app.router.add_get("/state", self._state)
        self.app.router.add_post("/switch", self._switch)
        self.app.router.add_get("/qr/{kind}.png", self._qr)
        self._runner = web.AppRunner(self.app, access_log=None)

    async def start(self, port: int) -> str:
        """Listens on `port`, or on any free one when another program has it; returns the page's address."""
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, "127.0.0.1", port).start()
        except OSError:
            await web.TCPSite(self._runner, "127.0.0.1", 0).start()
        self.port = self._runner.addresses[0][1]
        return f"http://localhost:{self.port}/"

    async def close(self) -> None:
        await self._runner.cleanup()

    def _urls(self) -> dict[str, str]:
        return {a.kind: f"http://{a.ip}:{self.game_port}" for a in self.addresses()} if self.friends.on else {}

    async def _page(self, request: web.Request) -> web.Response:
        return web.Response(body=PAGE.read_bytes(), content_type="text/html", headers=NO_STORE)

    async def _state(self, request: web.Request) -> web.Response:
        f = self.friends
        return web.json_response({"on": f.on, "locked": f.locked, "ready": f.ready, "play": play_url(self.game_port),
                                  "addresses": [{"kind": k, "url": u} for k, u in self._urls().items()]}, headers=NO_STORE)

    async def _switch(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            body = None
        on = body.get("on") if isinstance(body, dict) else None
        if not isinstance(on, bool):
            raise web.HTTPBadRequest(text='send {"on": true} or {"on": false}')
        try:
            self.friends.switch(on)
        except ValueError as e:
            raise web.HTTPConflict(text=str(e)) from None
        return web.json_response({"ok": True})

    async def _qr(self, request: web.Request) -> web.Response:
        url = self._urls().get(request.match_info["kind"])
        if url is None:
            raise web.HTTPNotFound()
        return web.Response(body=qr_png(deep_link(url)), content_type="image/png", headers=NO_STORE)
