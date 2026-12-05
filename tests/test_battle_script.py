"""Fixes to the client's battle script (battle_script.FIXES): they match the gamedata's script, clients download the
fixed script and the battle server plays it."""

from __future__ import annotations

import dataclasses

import pytest

from arcane_server import battle_script
from arcane_server.app import GAME


@pytest.fixture
def game(client):
    return client.http.app[GAME]


def test_every_fix_matches_the_gamedata_script_once(game):
    raw = bytes(game.gamedata.raw["battleScript"])
    assert battle_script.problems(raw) == []
    fixed = battle_script.decode(battle_script.fixed_script(raw))
    for f in battle_script.FIXES:
        assert fixed.count(f.replace) == 1 and f.find not in fixed


def test_a_fix_that_no_longer_matches_fails_the_startup_check(game, monkeypatch):
    raw = bytes(game.gamedata.raw["battleScript"])
    stale = dataclasses.replace(battle_script.FIXES[0], find="(this.not_in_the_script())")
    monkeypatch.setattr(battle_script, "FIXES", (stale,))
    battle_script.fixed_script.cache_clear()
    try:
        assert battle_script.problems(raw) and "found 0 times" in battle_script.problems(raw)[0]
    finally:
        battle_script.fixed_script.cache_clear()


def test_clients_download_the_fixed_script_in_its_own_slot(game):
    """The fixed script is written over the original's: every other byte of the file stays where it was."""
    from arcane_server import served_gamedata
    from arcane_server.handlers import passport

    original = passport.catalog(game).gamedata
    served = served_gamedata.served_gamedata(game, "http://test").data
    vec, size = battle_script.script_slot(served)
    assert battle_script.script_slot(original)[0] == vec
    assert served[vec + 4:vec + size] == battle_script.fixed_script(bytes(game.gamedata.raw["battleScript"]))


def test_the_delta_keeps_the_original_script_and_the_app_fixes_it(game):
    """A server that hands out no client files sends a delta with none of the script in it (old multiplayer apps
    get the original script, as before); the app writing its fixed script into the slot rebuilds the whole file."""
    from arcane_server import served_gamedata
    from arcane_server.handlers import passport

    original = passport.catalog(game).gamedata
    served = served_gamedata.served_gamedata(game, "http://test")
    d = served_gamedata.delta_for(game, served)
    assert len(d) < 64 * 1024
    rebuilt = bytearray(served_gamedata.apply_delta(original, d))
    vec, size = battle_script.script_slot(original)
    assert rebuilt[vec:vec + size] == original[vec:vec + size]
    battle_script.serve_fixed_script(rebuilt)
    assert bytes(rebuilt) == served.data


async def test_the_fix_list_is_served_for_the_multiplayer_app(aiohttp_client, settings):
    """GET /gamedata/<v>/battle-script-fixes.txt: every fix, one line per field (the patcher's ScriptFixes reads it),
    whether or not the server hands out client files."""
    from arcane_server.app import create_app

    server = await aiohttp_client(create_app(settings))
    r = await server.get("/gamedata/any/battle-script-fixes.txt")
    assert r.status == 200
    lines = (await r.text()).split("\n")
    assert lines[:2] == ["arcane-battle-script-fixes 1", f"field {battle_script._F_BATTLE_SCRIPT}"]
    got = [(lines[i][4:], lines[i + 1][5:], lines[i + 2][8:]) for i in range(2, len(lines) - 1, 3)]
    assert got == [(f.name, f.find, f.replace) for f in battle_script.FIXES]
    assert all("\n" not in f.find + f.replace for f in battle_script.FIXES)
