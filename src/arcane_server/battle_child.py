"""The battle server as a child of the game server (Settings.battle_child, ARCANE_BATTLE_CHILD=1): the offline app, where
the launcher starts only the game server and both run on the phone. The child starts with the game server, is
restarted when it exits (backing off while it keeps failing), and stops with it on every exit path: it gets a stdin
pipe only this process holds (parent_watch.py), so a game server that is killed takes it along and no battle server
of an earlier launch keeps the port with that launch's secret.

The child gets this process's environment (the same settings: data, secret, engine command) plus its port.
While it is down, registering a battle fails as with any unreachable battle server (pvp.register_remote: the
player's request gets an error and can be retried).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Awaitable, Callable, Sequence

from aiohttp import web

from arcane_server.config import Settings
from arcane_server.parent_watch import STOP_WITH_PARENT

log = logging.getLogger(__name__)

MIN_BACKOFF_S = 1.0
MAX_BACKOFF_S = 30.0
HEALTHY_S = 60.0  # a child that ran this long failed afresh: the backoff starts over
STOP_GRACE_S = 5.0  # a child that has not stopped this long after its stdin closed is killed


class BattleChild:
    """Runs `argv` with `env` until stopped, restarting it when it exits."""

    def __init__(self, argv: Sequence[str], env: dict[str, str], *,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.argv, self.env = tuple(argv), env
        self.sleep, self.clock = sleep, clock
        self.starts = 0
        self.proc: asyncio.subprocess.Process | None = None
        self._stopping = False
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="battle server child")

    async def _run(self) -> None:
        backoff = MIN_BACKOFF_S
        while not self._stopping:
            started = self.clock()
            try:
                self.proc = await asyncio.create_subprocess_exec(*self.argv, env=self.env,
                                                                 stdin=asyncio.subprocess.PIPE)
            except OSError:
                log.exception("the battle server could not start: %s", " ".join(self.argv))
            else:
                self.starts += 1
                log.info("battle server started (pid %d)", self.proc.pid)
                code = await self.proc.wait()
                if self._stopping:
                    return
                log.error("the battle server exited (code %s); restarting", code)
            if self.clock() - started >= HEALTHY_S:
                backoff = MIN_BACKOFF_S
            await self.sleep(backoff)
            backoff = min(backoff * 2, MAX_BACKOFF_S)

    async def stop(self) -> None:
        """Close the child's stdin (it shuts down cleanly: parent_watch.py); kill it if it does not."""
        self._stopping = True
        proc = self.proc
        if proc is not None and proc.returncode is None:
            if proc.stdin is not None:
                proc.stdin.close()
            try:
                await asyncio.wait_for(proc.wait(), STOP_GRACE_S)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass


def child_env(settings: Settings, base: dict[str, str]) -> dict[str, str]:
    """`base` (this process's environment) plus the battle server's port (Settings.battle_server's) and the stdin
    watch."""
    port = settings.battle_server.rsplit(":", 1)[-1]
    return {**base, "ARCANE_BATTLE_PORT": port, STOP_WITH_PARENT: "1"}


CHILD = web.AppKey("battle_child", BattleChild)


def setup(app: web.Application, settings: Settings) -> None:
    """Run the battle server as this game server's child (Settings.battle_child)."""
    if not settings.battle_child:
        return
    child = BattleChild((sys.executable, "-m", "arcane_server.battle_server"), child_env(settings, dict(os.environ)))
    app[CHILD] = child

    async def started(_: web.Application) -> None:
        child.start()

    async def stopped(_: web.Application) -> None:
        await child.stop()

    app.on_startup.append(started)
    app.on_cleanup.append(stopped)
