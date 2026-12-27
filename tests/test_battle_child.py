"""battle_child.py: the battle server as the game server's child (the offline app): restarted when it exits, with a
growing backoff, and stopped with the game server through its stdin (parent_watch.py)."""

from __future__ import annotations

import asyncio
import dataclasses
import os
import sys

from arcane_server import battle_child
from arcane_server.config import load_settings, settings_problems
from arcane_server.parent_watch import STOP_WITH_PARENT


async def test_a_child_that_exits_is_restarted_with_a_growing_backoff():
    waits: list[float] = []
    child = battle_child.BattleChild([sys.executable, "-c", "import sys; sys.exit(3)"], {}, clock=lambda: 0.0)

    async def sleep(s: float) -> None:
        waits.append(s)
        if len(waits) == 7:
            child._stopping = True

    child.sleep = sleep
    child.start()
    await child._task
    assert child.starts == 7 and child.proc.returncode == 3
    assert waits == [1, 2, 4, 8, 16, 30, 30]


async def test_a_child_that_ran_long_enough_backs_off_from_the_start_again():
    waits: list[float] = []
    now = iter([0.0, 0.0, 0.0, battle_child.HEALTHY_S, 100.0, 100.0])
    child = battle_child.BattleChild([sys.executable, "-c", "pass"], {}, clock=lambda: next(now))

    async def sleep(s: float) -> None:
        waits.append(s)
        if len(waits) == 3:
            child._stopping = True

    child.sleep = sleep
    child.start()
    await child._task
    assert waits == [1, 1, 2]  # the second run lasted HEALTHY_S: back to the first step


async def test_stopping_closes_the_childs_stdin_and_it_shuts_down_cleanly(tmp_path, monkeypatch):
    """A real server child: stop_with_parent plus aiohttp's run_app, as python -m arcane_server.battle_server runs."""
    monkeypatch.setattr(battle_child, "STOP_GRACE_S", 60)  # it is stopped while it still starts: slow on a busy machine
    marker = tmp_path / "stopped"
    code = (
        "import asyncio, sys\n"
        "from aiohttp import web\n"
        "from arcane_server.parent_watch import stop_with_parent\n"
        "app = web.Application()\n"
        f"app.on_cleanup.append(lambda _: asyncio.to_thread(open({str(marker)!r}, 'w').close))\n"
        "stop_with_parent(app)\n"
        "web.run_app(app, host='127.0.0.1', port=0, print=None)\n"
    )
    child = battle_child.BattleChild([sys.executable, "-c", code], {**os.environ, STOP_WITH_PARENT: "1"})
    child.start()
    while child.proc is None:
        await asyncio.sleep(0)
    await child.stop()
    assert child.proc.returncode == 0 and marker.exists() and child.starts == 1


def test_the_child_runs_on_the_battle_servers_port_and_stops_with_its_parent():
    s = dataclasses.replace(load_settings(), battle_server=":18091", battle_child=True)
    env = battle_child.child_env(s, {"ARCANE_PORT": "18090"})
    assert env == {"ARCANE_PORT": "18090", "ARCANE_BATTLE_PORT": "18091", STOP_WITH_PARENT: "1"}


def test_a_battle_child_needs_the_battle_servers_address(monkeypatch):
    monkeypatch.setenv("ARCANE_BATTLE_CHILD", "1")
    monkeypatch.delenv("ARCANE_BATTLE_SERVER", raising=False)
    assert any("ARCANE_BATTLE_CHILD=1 needs ARCANE_BATTLE_SERVER" in p for p in settings_problems(load_settings()))
