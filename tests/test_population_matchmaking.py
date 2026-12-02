"""The generated population as opponents: every mode that picks from it (PvP, Sorcerer's Tournament, Summoner
Showdown, friendly brawls, Club Conquest) finds opponents about as strong as the account that logged in, from every
starting state: a new account, an imported strong account alone, a new account then an imported strong one the same
day, and accounts taking turns. A strong account that arrives at once (an import, a switch to a stronger account)
is caught up with at once, not at the daily step; a weaker one still brings the population down at once; and the
generated players can reach what a top account fields (abilities, sorcerer stones, gear pieces: the client's rules
cap them, not a power multiplier)."""

from __future__ import annotations

import statistics

import pytest

from arcane_server import population
from arcane_server import population_growth as pg
from arcane_server.collection_power import collection_power
from arcane_server.config import load_settings
from arcane_server.game import playable_spells, playable_units
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import pvp
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.unit_stats import MAX_RARITY, rules_for
from conftest import require_client_data

SEED = 31
PLAYERS = 64  # a slice of the generated population (each keeps its place in the whole one's distribution)
RANGE = (0.85, 1.15)  # an opponent's squad power against mine that the PvP pick aims at (pick_pvp_opponent)


@pytest.fixture(scope="module")
def gd() -> Gamedata:
    require_client_data()
    return Gamedata.shared(load_settings().gamedata_json)


def _account(gd, level: int, units: int, rarity: int, gear: int, abilities: int, stone_grade: int,
             spell_level: int) -> pb.Player:
    """A player built by the client's rules: `units` playable heroes at `level`, `rarity`, gear tier `gear`, every
    ability at most `abilities` (as far as the gear tier allows), a sorcerer stone of grade `stone_grade` (0: none)."""
    rules = rules_for(gd)
    p = pb.Player(id="ME" + str(level), level=level)
    grades = sorted({s.unit_power for s in rules.stones.values()})
    stone = min((s.id for s in rules.stones.values() if grades.index(s.unit_power) + 1 == stone_grade), default=0)
    for row in sorted(playable_units(gd), key=lambda u: int(u["id"]))[:units]:
        u = rules.new_unit(int(row["id"]), rarity=max(rarity, int(row.get("unlockRarity", 1))), level=level,
                           gear_tier=gear)
        for i, allowed in enumerate(rules.ability_caps(u)):
            u.ability_level[i] = min(abilities, allowed)
        u.sorcerer_stone_id = stone
        rules.refresh(u)
        p.unit_inventory.append(u)
    for row in sorted(playable_spells(gd), key=lambda s: int(s["id"]))[:8]:
        rules.refresh_spell(p.spell_inventory.add(definition_id=int(row["id"]), level=spell_level))
    p.collection_power = collection_power(gd, p)
    return p


@pytest.fixture(scope="module")
def generated(gd) -> dict:
    doc = population.generate(gd, SEED)
    return {**doc, "players": doc["players"][:PLAYERS]}


@pytest.fixture(scope="module")
def top(gd) -> pb.Player:
    """A top account: level 90, 176 heroes at 7 stars and gear tier 10, abilities 4-5, top-grade stones."""
    return _account(gd, 90, 176, MAX_RARITY, 10, 5, 3, 4)


@pytest.fixture(scope="module")
def new(gd) -> pb.Player:
    """A new account: level 1, its three starting heroes."""
    return _account(gd, 1, 3, 1, 1, 1, 0, 1)


def _login(doc, gd, p: pb.Player, day: int):
    """What a login of `p` does to the population (population_growth.plan, then the adjustment it asks for)."""
    step = pg.plan(doc, collection_power(gd, p), day)
    if step is None:
        return doc
    return pg.adjust(doc, gd, collection_power(gd, p), day, up=step.up, catch_up=step.catch_up)


STATES = {
    "import only": ("top",),
    "new then import": ("new", "top"),
    "turns, back to the strong one": ("top", "new", "top", "new", "top"),
}


@pytest.fixture(scope="module")
def states(gd, top, new, generated):
    accounts = {"top": top, "new": new}
    out = {}
    for name, logins in STATES.items():
        doc = generated
        for who in logins:  # all on one game day: the day's first login, then the same day's others
            doc = _login(doc, gd, accounts[who], 1)
        out[name] = [population.parse_player(e) for e in doc["players"]]
    return out


@pytest.mark.parametrize("state", list(STATES))
def test_pvp_picks_an_opponent_in_range_the_same_day(gd, top, states, state):
    mine = pvp.pvp_squad(gd, top).power
    target = mine * (0.85 + min(6000, 7000) / 7000 * 0.3)
    ranked = sorted(states[state], key=lambda p: (abs(pvp.pvp_squad(gd, p).power - target), p.id))[:5]
    shares = [pvp.pvp_squad(gd, p).power / mine for p in ranked]
    assert all(RANGE[0] <= s <= RANGE[1] for s in shares), (state, [round(s, 2) for s in shares])


@pytest.mark.parametrize("state", list(STATES))
def test_tournament_brawl_and_showdown_have_opponents_as_strong(gd, top, states, state):
    """Sorcerer's Tournament ladders by defense squad, friendly brawls fight the friend's PvP squad, Summoner
    Showdown the strongest eligible characters of a season: each finds someone in range of the account."""
    pool = states[state]
    for squad in (pvp.defense_squad, pvp.pvp_squad):
        mine = squad(gd, top).power
        assert any(RANGE[0] <= squad(gd, p).power / mine <= RANGE[1] for p in pool), (state, squad.__name__)
    season = ss.seasons()[0]
    mine = ss.season_squad(gd, top, season)
    assert mine is not None
    theirs = [sq.power for p in pool if (sq := ss.season_squad(gd, p, season)) is not None]
    assert any(RANGE[0] <= t / mine.power <= RANGE[1] for t in theirs), state


@pytest.mark.parametrize("state", list(STATES))
def test_club_conquest_finds_a_club_of_its_strength(gd, top, states, state, generated):
    """Club Conquest matches by the average collection power of the participants: a club of generated players
    averages about the account's."""
    power = {p.id: p.collection_power for p in states[state]}
    clubs = [[power[m["id"]] for m in c["members"] if m["id"] in power] for c in generated["clubs"]]
    averages = [statistics.mean(c) for c in clubs if c]
    mine = top.collection_power
    assert any(RANGE[0] <= a / mine <= RANGE[1] for a in averages), (state, [round(a / mine, 2) for a in averages])


def test_a_new_account_still_starts_against_weak_opponents(gd, new, generated):
    doc = _login(generated, gd, new, 1)
    levels = [population.parse_player(e).level for e in doc["players"]]
    assert statistics.median(levels) <= 5


def test_ordinary_growth_still_takes_the_daily_step(gd, generated):
    """A human a little stronger than the last adjustment (a day of play) is followed at the daily step."""
    doc = generated
    h = int(statistics.median(collection_power(gd, population.parse_player(e)) for e in doc["players"]))
    doc = pg.adjust(doc, gd, h, 1)
    assert pg.plan(doc, int(h * 1.10), 1) is None  # same day, not much stronger: nothing
    step = pg.plan(doc, int(h * 1.10), 2)
    assert step is not None and step.up and not step.catch_up
    step = pg.plan(doc, int(h * 3), 1)  # an import / a switch to a far stronger account: at once
    assert step is not None and step.up and step.catch_up


def test_generated_players_can_reach_a_top_account(gd, top, generated):
    """What a generated hero can reach is the client's cap (abilities as the gear tier allows, a top-grade stone,
    the gear tier's pieces), so a fully grown generated player's saved squad is in range of a top account's
    strongest five (this account has every ability at its cap: stronger than most real ones)."""
    grown = pg.adjust(generated, gd, 2 * top.collection_power, 1, catch_up=True)
    best = max(pvp.pvp_squad(gd, population.parse_player(e)).power for e in grown["players"])
    assert best >= RANGE[0] * pvp.pvp_squad(gd, top).power
