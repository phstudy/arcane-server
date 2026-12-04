"""The event and passport catalogs are built once per Game when several threads ask at once (the startup warm-up
thread and the event loop): before, each built its own and the later replaced the first, so a caller could hold a
catalog the server no longer used (test_towers.test_a_tower_without_its_exchange_fails_the_start failed about half
the runs)."""

from __future__ import annotations

import threading
import time

import pytest

from arcane_server.app import GAME, ready
from arcane_server.handlers import events, passport


@pytest.mark.parametrize("module", [events, passport], ids=["events", "passport"])
async def test_concurrent_callers_get_one_catalog(module, server, monkeypatch):
    app = server.server.app
    await ready(app)  # the startup warm-up done: nothing else builds while the threads below ask
    game = app[GAME]
    module._CATALOGS.pop(game, None)
    if module is events:
        monkeypatch.setattr(events, "_SHARED", [])
    real, builds, got = module._build_catalog, [], []

    def slow(*args, **kwargs):
        builds.append(1)
        time.sleep(0.3)  # every thread asks before the first build ends
        return real(*args, **kwargs)

    monkeypatch.setattr(module, "_build_catalog", slow)
    threads = [threading.Thread(target=lambda: got.append(module.catalog(game))) for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(builds) == 1 and len({id(c) for c in got}) == 1 and module.catalog(game) is got[0]
