"""Summoner Showdown bolster: every round of every served season raises both sides to today's maximum, read off the
client's gamedata, with each sorcerer stone at its type's top grade and each spell at its top level. The class: every
season, every opponent source (the server-played population, the listed players of content/opponents/players.json when
there are any, another human of this server), own characters below, at and above the old per-season floors."""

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


def stone_lines(gd) -> list[list[int]]:
    """Every sorcerer stone type's grades, lowest first (offense G00, G01, G02 ...)."""
    rules = rules_for(gd)
    raised = {s.next_grade for s in rules.stones.values()}
    lines = []
    for sid in sorted(s for s in rules.stones if s not in raised):
        line = [sid]
        while rules.stones[line[-1]].next_grade:
            line.append(rules.stones[line[-1]].next_grade)
        lines.append(line)
    return lines


def with_stones(gd, squad):
    """`squad` with mixed sorcerer stones: different types at every grade (G00, G01, G02) and one character without
    one, so each side has stones to raise, one already at the top and one to leave empty."""
    rules = rules_for(gd)
    lines = stone_lines(gd)
    assert len(lines) >= 3 and all(len(line) == 3 for line in lines), lines
    picks = [lines[0][0], lines[1][1], lines[2][2], 0, lines[3 % len(lines)][0]]
    units = []
    for u, stone in zip(squad.units, picks):
        c = pb.Unit()
        c.CopyFrom(u)
        c.sorcerer_stone_id = stone
        units.append(rules.refresh(c))
    return type(squad)(units, list(squad.spells), squad.leader)


def check_side(gd, side, squad, owned) -> None:
    """One side of the battle: player level and every character / spell at the maximum it can reach (the sorcerer
    stone at its type's top grade, none stays none), and the battle's stats are those recomputed for the bolstered
    character, not the owned one's."""
    rules = rules_for(gd)
    b = ss.bolster(gd)
    assert side.player_level == b["player_level"]
    sent = [u for sq in side.squads for u in sq.units]
    assert [u.definition_id for u in sent] == [u.definition_id for u in squad.units]
    assert [u.definition_id for u in owned.units] == [u.definition_id for u in squad.units]
    top = {line[-1]: line for line in stone_lines(gd)}
    assert any(o.sorcerer_stone_id not in (0, *top) for o in owned.units)  # (a stone to raise on this side)
    for got, u, o in zip(sent, squad.units, owned.units):
        udef = rules.unit_def(u.definition_id) or {}
        assert (got.level, got.rarity) == (b["level"], b["stars"]), u.definition_id
        want_stone = rules.max_grade_stone(int(o.sorcerer_stone_id))
        assert u.sorcerer_stone_id == want_stone, (u.definition_id, o.sorcerer_stone_id)
        assert want_stone == 0 if not o.sorcerer_stone_id else o.sorcerer_stone_id in top[want_stone]  # type kept
        assert got.gear_tier == min(b["gear_tier"], len(udef.get("gearTiers") or [])), u.definition_id
        for aid, a in zip(rules.ability_ids(udef), udef.get("abilities") or []):
            if u.ability_level[aid] > 0:
                assert u.ability_level[aid] == len(a.get("levels") or []), (u.definition_id, aid)
        fresh = pb.Unit()
        fresh.CopyFrom(u)
        want = bb.player_unit(gd, rules.refresh(fresh))
        assert (got.health, got.offense, got.defense, got.power_rating) == (want.health, want.offense, want.defense,
                                                                             want.power_rating)
    for s in squad.spells:
        assert s.level == len(gd.by_id("spell")[s.definition_id].get("levels") or []) == b["spell_level"]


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
        own = with_stones(gd, at_level(gd, eligible, level, gear))
        mine = ss.bolstered_squad(gd, own, r)
        # against each opponent source, and against another human of this server (_match_human: both bolstered alike)
        pairs = [(p, with_stones(gd, sq)) for p, sq in them.values()] + [(me, own)]
        for p, owned in pairs:
            theirs = ss.bolstered_squad(gd, owned, r)
            bs = ss._bootstrap(gd, me, mine, p, theirs, r)
            for side, sq, o in zip(bs.players, (mine, theirs), (own, owned)):
                check_side(gd, side, sq, o)
    # the client is told the same values (squad select, round info)
    lta = ss.arena(game, r)
    u = lta.character_updated_stats
    assert (u.level, u.gear_tier, u.rarity, list(u.ability_level)) == (b["level"], b["gear_tier"], b["stars"],
                                                                        [b["ability_level"]] * 4)
    assert (lta.player_updated_stats_level, lta.spell_updated_stats_level) == (b["player_level"], b["spell_level"])
