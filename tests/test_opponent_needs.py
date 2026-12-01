"""opponent_needs.py: every mode that picks generated players as opponents by the squad they can field finds them,
however weak the human the population follows (population_growth.py never takes those squads away)."""

from __future__ import annotations

import dataclasses
import time
import uuid

import pytest
from conftest import GameClient

from arcane_server import clock, opponent_needs, opponents, population
from arcane_server import population_growth as pg
from arcane_server.app import GAME, create_app
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.requires_client_data


@pytest.fixture(scope="module")
def gd() -> Gamedata:
    return Gamedata.shared(load_settings().gamedata_json)


def _players(doc) -> list[pb.Player]:
    return [population.parse_player(e) for e in doc["players"]]


def test_the_generated_population_fields_every_mode(gd):
    doc = population.generate(gd, 31)
    assert opponent_needs.problems(gd, _players(doc)) == []
    assert doc[population.NEEDS_KEPT] is True


def test_a_population_that_cannot_field_a_mode_is_named(gd):
    p = _players(population.generate(gd, 31))[0]
    del p.unit_inventory[:]
    problems = opponent_needs.problems(gd, [p])
    assert any("Summoner Showdown" in x for x in problems) and any("PvP" in x for x in problems)
    assert len(problems) == len(ss.season_codes()) + 2


def test_following_a_new_account_keeps_every_squad_a_player_fielded(gd):
    """Down to a human far below the floor: every player still fields every mode / season it fielded before."""
    doc = population.generate(gd, 32)
    before = {p.id: opponent_needs.fielded(gd, p) for p in _players(doc)}
    out = pg.adjust(doc, gd, 800, 1, up=False)
    for p in _players(out):
        assert before[p.id] <= opponent_needs.fielded(gd, p), p.id
    assert opponent_needs.problems(gd, _players(out)) == []


def test_a_population_shrunk_before_the_needs_gets_them_back(gd, tmp_path):
    """A database whose population was adjusted before growth kept the needs (no NEEDS_KEPT): at startup every player
    gets back, from its seed's generation, what it fielded; the next login adjusts again."""
    from arcane_server.db import Database

    doc = population.generate(gd, 33)
    old = {k: v for k, v in doc.items() if k != population.NEEDS_KEPT}
    players = _players(doc)
    for p in players:  # what the old rule did: spare heroes dropped, the rest at 1 star, gear tier 1
        del p.unit_inventory[8:]
        for u in p.unit_inventory:
            u.rarity, u.gear_tier = 1, 1
    from google.protobuf import json_format

    old["players"] = [{**e, "player": json_format.MessageToDict(p)} for e, p in zip(doc["players"], players)]
    old.update(grown_day=5, human_power=800)
    assert opponent_needs.problems(gd, _players(old))
    db = Database(tmp_path / "db.sqlite3")
    population.stored(db, gd, 33)
    population.save(db, old)
    population.install(old)
    assert pg.restore_needs(db, gd) == len(players)
    now = population.load()
    assert now[population.NEEDS_KEPT] and "grown_day" not in now
    want = {p.id: opponent_needs.fielded(gd, p) for p in _players(doc)}
    assert all(want[p.id] <= opponent_needs.fielded(gd, p) for p in _players(now))
    assert pg.restore_needs(db, gd) == 0  # once


async def test_a_new_account_on_a_fresh_server_finds_opponents_in_every_mode(aiohttp_client, settings, monkeypatch):
    """The web E2E's Summoner Showdown run: a fresh server whose opponents are the generated players alone, the
    population following the one new account (single-player profile); the account is then raised to the arena's
    level with five eligible characters and starts a battle. PvP and the Sorcerer's Tournament too."""
    import test_summoner_showdown as t

    from arcane_server import game as g

    monkeypatch.setattr(g, "NEW_ACCOUNT_ALL_UNITS", False)  # a real new account: the tutorial's heroes
    monkeypatch.setattr(opponents, "toolkit_players", lambda game: [])
    monkeypatch.setattr(pg, "QUIET_S", 0)
    c0 = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)  # inside a round
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c0)
    clock.install(c0)
    single = dataclasses.replace(settings, toggles=dataclasses.replace(settings.toggles, population_growth="current"))
    server = await aiohttp_client(create_app(single))
    game = server.app[GAME]
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    if (task := pg.pending()) is not None:
        await task
    assert population.load()["human_power"] < 2000  # the population followed the new account down

    r = ss.active_round(game.settings.toggles, ss._now())
    p = game.player(c.public_id)
    p.level = 30
    for uid in r.season().units[:5]:
        if not any(u.definition_id == uid for u in p.unit_inventory):
            p.unit_inventory.add(definition_id=uid, rarity=3, gear_tier=3, level=10)
    for sid in r.season().spells[:2]:
        if not any(s.definition_id == sid for s in p.spell_inventory):
            p.spell_inventory.add(definition_id=sid, level=1)
    game.save(c.public_id)

    await t.join(c, r)
    units, spells = t.squad(c, r)
    lta = await t.start(c, r, units, spells)
    assert lta.opponent.id and lta.opponent.id in {e["player"]["id"] for e in population.players()}

    pvp = await c.call("pvp_find_match", pb.PvpFindMatchRequest(units=units, spells=spells, leader_unit=units[0]),
                       pb.PvpFindMatchResponse)
    assert pvp.result == pb.SUCCESS_ae72 and pvp.opponent.id
    lobby = await c.call("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
    assert lobby.opponents and all(len(o.units) == 5 for o in lobby.opponents)
    await c.ws.close()
