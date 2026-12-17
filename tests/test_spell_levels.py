"""Spell levels stay within the client's gamedata: each spell's top level is its number of gamedata levels
(UnitRules.spell_top, 4 for every v29 spell; spell upgrades in the game stop there). Generated players were drawn up to
level 10 and Club Conquest stand-ins got level 5 before 0.16.7. The class: every place a player's spell is made
(UnitRules.new_spell only), every place one is loaded (stored accounts, server-played and listed players, the stored
population at startup), and the startup check that fails when a generator makes one again."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.protobuf import json_format

from arcane_server import opponents, population
from arcane_server import population_growth as pg
from arcane_server.app import GAME, create_app
from arcane_server.collection_power import collection_power
from arcane_server.config import load_settings
from arcane_server.db import Database
from arcane_server.game import conform_to_client, playable_spells
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import club_war as cw
from arcane_server.handlers import clubs
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.unit_stats import rules_for
from conftest import require_client_data

SRC = Path(__file__).resolve().parents[1] / "src" / "arcane_server"
TOP = 4  # every v29 spell's gamedata levels


@pytest.fixture(scope="module")
def gd() -> Gamedata:
    require_client_data()
    return Gamedata.shared(load_settings().gamedata_json)


def _spell(gd) -> int:
    return int(playable_spells(gd)[0]["id"])


def test_spell_top_is_the_gamedata_levels(gd):
    rules = rules_for(gd)
    assert {rules.spell_top(int(s["id"])) for s in gd.table("spell")} == {TOP}
    sid = _spell(gd)
    assert [rules.new_spell(sid, lv).level for lv in (0, 1, 3, 4, 5, 10)] == [1, 1, 3, 4, 4, 4]
    assert rules.new_spell(sid, 10).power_rating == rules.spell_power_rating(TOP) < rules.spell_power_rating(10)


def _raw_spell_builds(path: Path, root: Path = SRC) -> list[str]:
    """`x.spell_inventory.add(...)` and `pb.Spell(..., level=...)` calls: spells built without the cap."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (isinstance(f, ast.Attribute) and f.attr == "add" and isinstance(f.value, ast.Attribute)
                and f.value.attr == "spell_inventory"):
            out.append(f"{path.relative_to(root)}:{node.lineno} spell_inventory.add(...)")
        name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
        if name == "Spell" and any(k.arg == "level" for k in node.keywords):
            out.append(f"{path.relative_to(root)}:{node.lineno} Spell(level=...)")
    return out


def test_spells_are_made_only_by_new_spell():
    found = [x for path in sorted(SRC.rglob("*.py")) if path.name != "unit_stats.py" and "proto" not in path.parts
             for x in _raw_spell_builds(path)]
    assert found == [], (
        "a player's spell is built without its level cap: use rules_for(gd).new_spell(spell_id, level) (it keeps the "
        "level within 1 .. the spell's gamedata levels and sets its power), and append it to spell_inventory:\n  "
        + "\n  ".join(found))


def test_the_check_sees_a_raw_build(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("def f(p, pb):\n    p.spell_inventory.add(definition_id=1, level=9)\n    return pb.Spell(level=9)\n",
                   encoding="utf-8")
    assert len(_raw_spell_builds(bad, tmp_path)) == 2


@pytest.mark.parametrize("seed", [1, 21, 31])
def test_generated_players_own_spells_within_their_top(gd, seed):
    rules = rules_for(gd)
    doc = population.generate(gd, seed, include_free_agents=True)
    players = [population.parse_player(e) for e in doc["players"]]
    assert [x for p in players for x in rules.spell_problems(p)] == []
    levels = {s.level for p in players for s in p.spell_inventory}
    assert TOP in levels and max(levels) == TOP  # (the draw still reaches the top)


def test_a_stored_account_is_capped_when_it_loads(server, client):
    """A DB account conformed under an earlier rule (its blob marked conformed with the old key) holding a level-7
    spell: the next load conforms it again (conform_key covers game.py / unit_stats.py) and stores the capped level."""
    game = server.app[GAME]
    gd = game.gamedata
    pid = client.public_id
    p = game.player(pid)
    sid = _spell(gd)
    del p.spell_inventory[:]
    p.spell_inventory.append(pb.Spell(definition_id=sid, level=7, power_rating=rules_for(gd).spell_power_rating(7)))
    game.db.save_player(p)
    game.db.mark_conformed(pid, "before-the-cap", p.SerializeToString())
    game._players.pop(pid)
    s = next(s for s in game.player(pid).spell_inventory if s.definition_id == sid)
    assert (s.level, s.power_rating) == (TOP, rules_for(gd).spell_power_rating(TOP))
    stored = pb.Player.FromString(game.db.load_player_blob(pid))
    assert next(s.level for s in stored.spell_inventory if s.definition_id == sid) == TOP


def test_server_played_and_imported_players_are_capped(gd):
    """conform_to_client (server-played players' served copies, imports) caps every spell."""
    p = pb.Player(id="X")
    p.spell_inventory.append(pb.Spell(definition_id=_spell(gd), level=9))
    assert conform_to_client(gd, p)
    assert p.spell_inventory[0].level == TOP and rules_for(gd).spell_problems(p) == []
    assert not conform_to_client(gd, p)


def test_listed_players_are_capped(gd):
    rec = {"id": "T1", "username": "t", "level": 90, "units": [], "squads": {},
           "spells": [{"id": _spell(gd), "level": 6}]}
    p = opponents.toolkit_player(gd, rec)
    assert [s.level for s in p.spell_inventory] == [TOP]


def test_club_war_stand_ins_own_top_level_spells(server, monkeypatch):
    game = server.app[GAME]
    monkeypatch.setattr(clubs, "member_profile", lambda g, pid: SimpleNamespace(username="Sheet Name", level=90,
                                                                              avatar_id=0))
    p = cw._synth_player(game, "STANDIN-SPELLS")
    assert p.spell_inventory and {s.level for s in p.spell_inventory} == {TOP}


def _with_raised_spells(gd, doc: dict, count: int = 10) -> tuple[dict, list[str]]:
    """`doc` with its first `count` players owning a level-8 spell (as populations drawn before the cap did)."""
    old = {**doc, "players": list(doc["players"])}
    sid = _spell(gd)
    victims = []
    for i, e in enumerate(old["players"][:count]):
        p = population.parse_player(e)
        p.spell_inventory.append(pb.Spell(definition_id=sid, level=8, power_rating=rules_for(gd).spell_power_rating(8)))
        old["players"][i] = {**e, "player": json_format.MessageToDict(p)}
        victims.append(p.id)
    return old, victims


def _check_capped(gd, victims: list[str]) -> None:
    rules = rules_for(gd)
    now = {e["player"]["id"]: population.parse_player(e) for e in population.load()["players"]}
    for pid in victims:
        p = now[pid]
        assert rules.spell_problems(p) == [] and p.collection_power == collection_power(gd, p), pid
        assert all(s.power_rating == rules.spell_power_rating(s.level) for s in p.spell_inventory)


def test_a_stored_population_is_capped(gd, tmp_path):
    """cap_spells stores a population drawn before the cap with each spell at its top, power and collection power
    recomputed; a capped population is not stored again."""
    old, victims = _with_raised_spells(gd, population.generate(gd, 29))
    db = Database(tmp_path / "db.sqlite3")
    population.stored(db, gd, 29)
    population.save(db, {**old, "grown_day": 5})
    population.install({**old, "grown_day": 5})
    assert pg.cap_spells(db, gd) == len(victims)
    _check_capped(gd, victims)
    assert "grown_day" not in population.load()  # (the next login adjusts the capped players again)
    assert population.stored(db, gd)["players"] == population.load()["players"]  # (stored, not only installed)
    assert pg.cap_spells(db, gd) == 0


async def test_the_server_caps_a_stored_population_when_it_starts(aiohttp_client, settings):
    """A restart on a database whose population owns spells above the top: create_app caps it before serving."""
    await aiohttp_client(create_app(settings))
    gd = Gamedata.shared(settings.gamedata_json)
    old, victims = _with_raised_spells(gd, population.load())
    db = Database(settings.db_path)
    population.save(db, old)
    population.install(population.EMPTY)
    again = await aiohttp_client(create_app(settings))
    assert again.server.app[GAME]
    _check_capped(gd, victims)


def test_the_startup_check_fails_on_a_spell_above_its_top(server, monkeypatch):
    game = server.app[GAME]
    gd = game.gamedata
    assert opponents.spell_level_problems(game) == []
    doc = population.generate(gd, opponents.SPELL_CHECK_SEED, include_free_agents=True)
    p = population.parse_player(doc["players"][0])
    p.spell_inventory.append(pb.Spell(definition_id=_spell(gd), level=TOP + 1))
    bad = {**doc, "players": [{**doc["players"][0], "player": json_format.MessageToDict(p)}]}
    monkeypatch.setattr(population, "generate", lambda *a, **k: bad)
    problems = opponents.spell_level_problems(game)
    assert problems and f"level {TOP + 1} > top {TOP}" in problems[0]
