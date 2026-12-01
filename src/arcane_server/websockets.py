"""Open websockets close when a server stops.

aiohttp's shutdown waits for every running request handler (up to run_app's shutdown_timeout, 60 s) and a websocket
handler runs until its client goes: a stop with a player connected (Ctrl-C in the desktop app with the game open in
the browser) hung until the supervisor killed the server after its grace. Each server tracks its sockets here and
closes them on shutdown (GOING_AWAY: the client reconnects later), after the game server's maintenance message.
"""

from __future__ import annotations

import weakref

from aiohttp import WSCloseCode, web

SOCKETS = web.AppKey("websockets", weakref.WeakSet)


def install(app: web.Application) -> None:
    """Call after the app's other on_shutdown callbacks that still send on the sockets."""
    app[SOCKETS] = weakref.WeakSet()
    app.on_shutdown.append(_close_all)


def track(request: web.Request, ws: web.WebSocketResponse) -> None:
    request.app[SOCKETS].add(ws)


async def _close_all(app: web.Application) -> None:
    for ws in list(app[SOCKETS]):
        await ws.close(code=WSCloseCode.GOING_AWAY, message=b"server stopping")
