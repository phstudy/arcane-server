"""A server started by a supervisor (local.py, the desktop app, battle_child.py) stops when the supervisor is gone.

The supervisor gives each child a stdin pipe that only it holds and never writes to. With ARCANE_STOP_WITH_PARENT=1,
stop_with_parent(app) reads that stdin in a background thread; when it ends (the supervisor exited, crashed, was
killed, or closed it to stop the child) the server stops as on Ctrl-C: aiohttp's GracefulExit, raised on the app's
event loop, and run_app shuts down cleanly. This works the same on every OS, unlike a parent-death signal (Linux only).

The stop is raised on the loop only while the app serves (from its startup until its shutdown begins): a stdin that
ends while the server still starts stops it once it serves (raised earlier, nothing would catch it: an unclean exit,
on Windows 0xC000013A), and one that ends after the shutdown began changes nothing (the process is exiting).
"""

from __future__ import annotations

import asyncio
import os
import sys
import threading

from aiohttp import web

STOP_WITH_PARENT = "ARCANE_STOP_WITH_PARENT"


class _Watch:
    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.serving = threading.Event()  # set at the app's startup
        self.stopping = False  # set on the loop as the app's shutdown begins

    async def started(self, _: web.Application) -> None:
        self.loop = asyncio.get_running_loop()
        self.serving.set()

    async def shutting_down(self, _: web.Application) -> None:
        self.stopping = True

    def _exit(self) -> None:  # on the loop
        if not self.stopping:
            raise web.GracefulExit()  # a SystemExit: it leaves the loop, run_app catches it and cleans up

    def run(self, fd: int) -> None:
        # the raw descriptor, not sys.stdin: a daemon thread blocked inside a buffered reader holds its lock, and the
        # interpreter aborts at exit when it cannot take that lock
        try:
            while os.read(fd, 1 << 16):
                pass
        except OSError:
            pass
        self.serving.wait()
        assert self.loop is not None  # set before serving
        try:
            self.loop.call_soon_threadsafe(self._exit)
        except RuntimeError:  # the loop is closed: run_app has returned, the process is exiting
            pass


def stop_with_parent(app: web.Application) -> None:
    """Call before web.run_app(app): with ARCANE_STOP_WITH_PARENT=1, the app stops when its stdin ends."""
    if os.environ.get(STOP_WITH_PARENT) != "1" or sys.stdin is None:
        return
    watch = _Watch()
    app.on_startup.append(watch.started)
    app.on_shutdown.insert(0, watch.shutting_down)  # first: no stop lands while the shutdown runs
    threading.Thread(target=watch.run, args=(sys.stdin.fileno(),), name="parent-watch", daemon=True).start()
