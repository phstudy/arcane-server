"""The guard of the desktop app's own pages (setup_page.py, friends_page.py): only this computer's browser may use them.

They listen on the loopback address; the guard answers only requests whose Host is this server (no DNS rebinding) and
refuses writes whose Origin is another site."""

from __future__ import annotations

from collections.abc import Callable

from aiohttp import web

LOOPBACK_NAMES = ("localhost", "127.0.0.1", "[::1]")


def only_this_computer(port: Callable[[], int], path: str = "/"):
    """The middleware for a server listening on `port()`; `path` is the page a refused visitor is pointed to."""

    @web.middleware
    async def guard(request: web.Request, handler):
        allowed = {f"{name}:{port()}" for name in LOOPBACK_NAMES}
        if request.host not in allowed:
            raise web.HTTPForbidden(text=f"open this page as http://localhost:{port()}{path}")
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin is not None and origin.removeprefix("http://") not in allowed:
            raise web.HTTPForbidden(text="cross-site request refused")
        return await handler(request)

    return guard
