"""Summoner Showdown bolster: every round of every served season raises both sides to today's maximum, read off the
client's gamedata. The class: every season, every opponent source (the server-played population, the listed players
of content/opponents/players.json when there are any, another human of this server), own characters below, at and
above the old per-season floors."""

from __future__ import annotations

import time

import pytest

from arcane_server import battle_bootstrap as bb
from arcane_server import clock, opponents
from arcane_server.app import GAME
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.unit_stats import MAX_RARITY, rules_for

# One round of each served season (the rotation: season index i -> seasons()[i % len]); a fixed game calendar.
ROUND_INDICES = [i * ss.ROUNDS_PER_SEASON + i % ss.ROUNDS_PER_SEASON for i in range(len(ss.seasons()))]


@pytest.fixture(autouse=True)
def _fixed_clock(monkeypatch):
    c = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c)
    clock.install(c)


def test_bolster_is_the_gamedata_maximum(server):
    gd = server.app[GAME].gamedata
    rules = rules_for(gd)
    levels = gd.single("constants")["playerLevelTable"]["levels"]
    assert ss.bolster(gd) == {"level": rules.max_unit_level, "player_level": len(levels) - 1, "stars": MAX_RARITY,
                              "gear_tier": 10, "ability_level": 5, "spell_level": 4}
    assert (rules.max_unit_level, len(levels) - 1) == (90, 90)


def at_level(gd, squad, level: int, gear: int):
    """`squad` with every character at `level` / gear tier `gear` (below, at or above the old floors)."""
    rules = rules_for(gd)
    units = []
    for u in squad.units:
        c = pb.Unit()
        c.CopyFrom(u)
        c.level = level
        c.gear_tier = min(gear, len((rules.unit_def(c.definition_id) or {}).get("gearTiers") or []) or gear)
        units.append(rules.refresh(c))
    return type(squad)(units, list(squad.spells), squad.leader)


def check_side(gd, side, squad) -> None:
    """One side of the battle: player level and every character / spell at the maximum it can reach, and the battle's
    stats are those recomputed for the bolstered character, not the owned one's."""
    rules = rules_for(gd)
    b = ss.bolster(gd)
    assert side.player_level == b["player_level"]
    sent = [u for sq in side.squads for u in sq.units]
    assert [u.definition_id for u in sent] == [u.definition_id for u in squad.units]
    for got, u in zip(sent, squad.units):
        udef = rules.unit_def(u.definition_id) or {}
        assert (got.level, got.rarity) == (b["level"], b["stars"]), u.definition_id
        assert got.gear_tier == min(b["gear_tier"], len(udef.get("gearTiers") or [])), u.definition_id
        for aid, a in zip(rules.ability_ids(udef), udef.get("abilities") or []):
            if u.ability_level[aid] > 0:
                assert u.ability_level[aid] == len(a.get("levels") or []), (u.definition_id, aid)
        fresh = pb.Unit()
        fresh.CopyFrom(u)
        want = bb.player_unit(gd, rules.refresh(fresh))
        assert (got.health, got.offense, got.defense, got.power_rating) == (want.health, want.offense, want.defense,
                                                                             want.power_rating)
    for s in squad.spells:  # (server-played players own spells past the top level: raise only, kept)
        assert s.level >= len(gd.by_id("spell")[s.definition_id].get("levels") or []) == b["spell_level"]


@pytest.mark.parametrize("index", ROUND_INDICES)
async def test_every_round_bolsters_both_sides_to_the_maximum(server, client, index):
    game = server.app[GAME]
    gd = game.gamedata
    b = ss.bolster(gd)
    r = ss.round_at(game.settings.toggles, index)
    me = game.player(client.public_id)
    them = {}
    for name, pool in (("population", opponents.population_players(game)), ("listed", opponents.toolkit_players(game))):
        found = next(((p, sq) for p in pool if (sq := ss.opponent_squad(gd, p, r)) is not None), None)
        if found:
            them[name] = found
    assert "population" in them, sorted(them)
    eligible = them["population"][1]  # the squad this server's own player fields (any 5 + 2 eligible ones)
    for level, gear in ((30, 3), (80, 9), (b["level"], b["gear_tier"])):
        mine = ss.bolstered_squad(gd, at_level(gd, eligible, level, gear), r)
        # against each opponent source, and against another human of this server (_match_human: both bolstered alike)
        pairs = [(p, ss.bolstered_squad(gd, sq, r)) for p, sq in them.values()] + [(me, mine)]
        for p, theirs in pairs:
            bs = ss._bootstrap(gd, me, mine, p, theirs, r)
            for side, sq in zip(bs.players, (mine, theirs)):
                check_side(gd, side, sq)
    # the client is told the same values (squad select, round info)
    lta = ss.arena(game, r)
    u = lta.character_updated_stats
    assert (u.level, u.gear_tier, u.rarity, list(u.ability_level)) == (b["level"], b["gear_tier"], b["stars"],
                                                                        [b["ability_level"]] * 4)
    assert (lta.player_updated_stats_level, lta.spell_updated_stats_level) == (b["player_level"], b["spell_level"])
