"""websockets.py: a server with a connected websocket stops at once, the client told GOING_AWAY."""

from __future__ import annotations

import asyncio
import time

import aiohttp
from aiohttp import WSCloseCode, web

from arcane_server import websockets


def _app(tracked: bool) -> web.Application:
    app = web.Application()

    async def handler(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if tracked:
            websockets.track(request, ws)
        async for _ in ws:
            pass
        return ws

    app.router.add_get("/", handler)
    if tracked:
        websockets.install(app)
    return app


async def _stop_with_a_client(tracked: bool) -> tuple[float, int | None]:
    runner = web.AppRunner(_app(tracked), shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    async with aiohttp.ClientSession() as s, s.ws_connect(f"http://127.0.0.1:{port}/") as ws:
        await asyncio.sleep(0.1)
        t = time.monotonic()
        await runner.cleanup()
        took = time.monotonic() - t
        msg = await ws.receive(timeout=5)
        return took, msg.data if msg.type == aiohttp.WSMsgType.CLOSE else None


async def test_a_connected_websocket_does_not_hold_the_shutdown():
    took, code = await _stop_with_a_client(tracked=True)
    assert took < 0.5 and code == WSCloseCode.GOING_AWAY
    took, _ = await _stop_with_a_client(tracked=False)  # what the servers did: the whole shutdown_timeout
    assert took >= 0.9
