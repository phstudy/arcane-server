"""Fixes to the client's battle script (battle_script.FIXES): they match the gamedata's script, clients download the
fixed script and the battle server plays it."""

from __future__ import annotations

import dataclasses
import random
import re

import pytest

from arcane_server import battle_script, flatbuf
from arcane_server.app import GAME


@pytest.fixture
def game(client):
    return client.http.app[GAME]


def test_every_fix_matches_the_gamedata_script_once(game):
    raw = bytes(game.gamedata.raw["battleScript"])
    assert battle_script.problems(raw) == []
    js = battle_script.decode(raw)
    for f in battle_script.FIXES:  # one by one, as the multiplayer app applies the list
        assert js.count(f.find) == 1 and f.find != f.replace, f.name
        js = js.replace(f.find, f.replace)
    assert battle_script.decode(battle_script.fixed_script(raw)) == js
    names = [f.name for f in battle_script.FIXES]
    assert len(set(names)) == len(names)
    assert all(f.replace and "\n" not in f.why for f in battle_script.FIXES)


def test_a_fix_that_no_longer_matches_fails_the_startup_check(game, monkeypatch):
    raw = bytes(game.gamedata.raw["battleScript"])
    stale = dataclasses.replace(battle_script.FIXES[0], find="(this.not_in_the_script())")
    monkeypatch.setattr(battle_script, "FIXES", (stale,))
    battle_script.fixed_script.cache_clear()
    try:
        assert battle_script.problems(raw) and "found 0 times" in battle_script.problems(raw)[0]
    finally:
        battle_script.fixed_script.cache_clear()


RANDOM_PICK = re.compile(r"\[tt\.Mx\(([\w$]+)\.length\)\]\.")  # list[random index].member: a random pick used at once


def _unguarded_random_picks(js: str) -> list[int]:
    """Where the script uses a random element of a list right away (a property or a method of it) with no check that
    the list has one: an empty list reads a property of undefined and the battle fails. A pick that is only stored
    and checked later (`n=t[tt.Mx(t.length)];n&&...`) is not one; a length check in the 300 characters before is."""
    out = []
    for m in RANDOM_PICK.finditer(js):
        v = re.escape(m.group(1))
        if not re.search(rf"0<\(?{v}\.length|0<\({v}=|{v}\.length(&&|>0)|!{v}\.length", js[max(0, m.start() - 300):m.start()]):
            out.append(m.start())
    return out


def test_no_random_pick_is_used_without_a_length_check(game):
    """The class of doc-basic-on-imposter: a list that is never empty for the unit the ability was written for can be
    empty for another caster (Pain and Panic's Imposter keeps their own categories) or in another line-up. The
    original script has exactly that one site; the fixed script has none."""
    raw = bytes(game.gamedata.raw["battleScript"])
    original = battle_script.decode(raw)
    # the script's random-index helper (minified name, per client build): a new build renames it, update RANDOM_PICK
    assert original.count("[tt.Mx(") > 100
    assert len(_unguarded_random_picks(original)) == 1
    assert _unguarded_random_picks(battle_script.decode(battle_script.fixed_script(raw))) == []


def test_clients_download_the_fixed_script_in_its_own_slot(game):
    """The fixed script is written over the original's: every other byte of the file stays where it was."""
    from arcane_server import served_gamedata
    from arcane_server.handlers import passport

    original = passport.catalog(game).gamedata
    served = served_gamedata.served_gamedata(game, "http://test").data
    vec, size = battle_script.script_slot(served)
    assert battle_script.script_slot(original)[0] == vec
    assert served[vec + 4:vec + size] == battle_script.fixed_script(bytes(game.gamedata.raw["battleScript"]))


@pytest.mark.parametrize("past_slot", [False, True])
def test_the_delta_keeps_the_original_script_and_the_app_fixes_it(game, monkeypatch, past_slot):
    """A server that hands out no client files sends a delta with none of the script in it (old multiplayer apps
    get the original script, as before); the app writing its fixed script into its copy rebuilds the whole file, in
    the slot or, for a script past it, after the end (where other serving steps already made the file longer)."""
    from arcane_server import served_gamedata
    from arcane_server.handlers import passport

    if past_slot:
        rnd = random.Random(2)
        noise = "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(1_200_000))
        monkeypatch.setattr(battle_script, "FIXES", (*battle_script.FIXES, battle_script.Fix(
            name="past-the-slot", find="function ai(t,n,i){", replace=f"function ai(t,n,i){{var __pad='{noise}';",
            why="test")))
        battle_script.fixed_script.cache_clear()
    original = passport.catalog(game).gamedata
    served = served_gamedata.served_gamedata(game, "http://test")
    d = served_gamedata.delta_for(game, served)
    assert len(d) < 64 * 1024
    rebuilt = bytearray(served_gamedata.apply_delta(original, d))
    vec, size = battle_script.script_slot(original)
    assert rebuilt[vec:vec + size] == original[vec:vec + size]
    battle_script.serve_fixed_script(rebuilt)
    assert bytes(rebuilt) == served.data
    assert (battle_script.script_slot(served.data)[0] != vec) == past_slot
    battle_script.fixed_script.cache_clear()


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


def test_a_script_larger_than_its_slot_is_appended_and_the_delta_keeps_the_original(game):
    """A script past the slot's size (the search inside the script: battle_server/insearch.py) goes after the file's
    end, 4-aligned, the field pointing to it; every byte before stays but the field's offset. Without it the file is
    the original again (what a gamedata delta describes), and writing the same script rebuilds the served file."""
    from arcane_server.handlers import passport

    original = passport.catalog(game).gamedata
    vec, size = battle_script.script_slot(original)
    rnd = random.Random(1)  # text that does not compress: a script past the slot
    big = battle_script.encode("var x='" + "".join(rnd.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(1_200_000)) + "';", 9)
    assert len(big) > size
    buf = bytearray(original)
    battle_script.write_script(buf, big)
    at, n = battle_script.script_slot(buf)
    assert at % 4 == 0 and at >= len(original) and bytes(buf[at + 4:at + n]) == big and at + n == len(buf)
    pos = flatbuf.field(original, flatbuf.root(original), flatbuf.field_index("StaticGamedata", "battleScript"))
    assert buf[:pos] == original[:pos] and buf[pos + 4:len(original)] == original[pos + 4:]  # but the field's offset
    assert battle_script.without_fixed_script(bytes(buf), original) == original
    small = bytearray(original)
    battle_script.write_script(small, big[:size - 4])  # what fits stays in its slot
    assert battle_script.script_slot(small)[0] == vec and len(small) == len(original)
