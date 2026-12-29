"""Events whose villain has an AI written for him in the battle script fight with it (event_rosters.EVENT_AIS), and
every ability such an AI casts can be cast: one sent as a passive is never cast, and a fixed turn order waits for it."""

from __future__ import annotations

import re
from collections import Counter

import pytest

from arcane_server import raid_kits, script_minions
from arcane_server.event_rosters import EVENT_AIS
from arcane_server.handlers import events as ev
from arcane_server.proto import serverproto_pb2 as pb

GOTHEL, GUARD, GABBY, DUMMY = 866581377337313, 4009699280455776, 6845400675393552, 4518135635864306
MEMORY_GUARD = 3065395847079534
MOTHER_KNOWS_BEST, LETS_BE_FRIENDS = 2021021100000002, 7131609029447898
# The two Platinum battles have the Syndrome guards of the AI written for Heroic Showdown, but not the Syndrome it
# watches: without him it plays as the common one.
WITHOUT_ITS_VILLAIN = {5612093870412231, 5612093870412232}


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


def ai_classes(src: str) -> dict[int, str]:
    """AI content id -> its class in the script."""
    return {int(i, 0): c for i, c in re.findall(r"case (0x[0-9a-f]+|\d+):\w+\.\w+\(new ([\w$]+)\)", src)}


def named(src: str, cls: str) -> dict[str, set[int]]:
    """Unit class -> the ability slots the AI class looks for on it."""
    parts = re.split(r"\w+ instanceof ([\w$]+)", raid_kits._body(src, cls))
    return {c: {int(n) for n in re.findall(r"\b(\d)==\w\.fn\b", code)}
            for c, code in zip(parts[1::2], parts[2::2])}


def enemies(game, event: int) -> dict[int, pb.BattleLib_Bootstrap.Unit]:
    cat = ev.catalog(game)
    e = cat.events[event]
    out = {}
    for t in e.tiers:
        bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), ev.event_enemy_plan(game.gamedata, cat, e, t),
                                1, [], [], 0, seed=1)
        out |= {u.definition_id: u for p in bs.players if not p.is_human for sq in p.squads for u in sq.units}
    return out


def test_every_event_uses_the_ai_written_for_its_enemies(game):
    """No event fights with the common AI while another one names a unit of its line-up."""
    src = raid_kits.script(game.gamedata)
    ais = {i: set(named(src, c)) for i, c in ai_classes(src).items()}
    assert set(EVENT_AIS.values()) <= set(ais)
    wrong = {}
    for cid, e in ev.catalog(game).events.items():
        if cid in WITHOUT_ITS_VILLAIN:
            continue
        mine = {c[0] for u in enemies(game, cid) if (c := raid_kits.unit_class(src, u))}
        fit = {i for i, classes in ais.items() if classes & mine}
        if fit and EVENT_AIS.get(cid) not in fit:
            wrong[cid] = fit
        if not fit and cid in EVENT_AIS:
            wrong[cid] = "its AI names none of its enemies"
    assert wrong == {}


def test_every_ability_a_villains_ai_names_can_be_cast(game):
    src = raid_kits.script(game.gamedata)
    ais = ai_classes(src)
    dead = []
    for cid, ai in EVENT_AIS.items():
        slots = named(src, ais[ai])
        for uid, u in enemies(game, cid).items():
            want = slots.get(raid_kits.unit_class(src, uid)[0], set())
            dead += [(cid, uid, s) for s in want - {a.id for a in u.abilities if a.activated and a.ability_type != 4}]
    assert dead == []


def test_the_enemies_play_the_events_ai(game):
    cat = ev.catalog(game)
    for cid, e in cat.events.items():
        for t in e.tiers:
            p = ev.event_enemy_plan(game.gamedata, cat, e, t)
            assert p.ai == EVENT_AIS.get(cid, ev.EVENT_AI), cid
            bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), p, 1, [], [], 0, seed=1)
            assert [q.ai_content_id for q in bs.players if not q.is_human] == [p.ai]


def test_mother_gothel_can_call_a_royal_guard(game):
    summon = next(a for a in enemies(game, MOTHER_KNOWS_BEST)[GOTHEL].abilities if a.id == 4)
    assert (summon.ability_type, summon.activated, summon.add_unit.definition_id) == (3, True, GUARD)


def test_gabby_gabby_acts(game):
    """Her basic attack orders the Dummies about; her own strike comes once they fell."""
    gabby = enemies(game, LETS_BE_FRIENDS)[GABBY]
    assert [(a.id, a.ability_type, a.activated) for a in gabby.abilities] == [(0, 1, True), (1, 3, True), (2, 3, True)]
    assert gabby.abilities[2].add_unit.definition_id == DUMMY
    # her strike runs along a row: pointed at an enemy, or it would be her own side's
    assert [(a.target_enemy, a.target_ally, a.target_self) for a in gabby.abilities] == [(True, False, False)] * 3


def test_the_memory_guard_can_taunt(game):
    u = script_minions.templates(game.gamedata)[MEMORY_GUARD]
    assert Counter(a.ability_type for a in u.abilities if a.activated) == {1: 1, 3: 3}


# --- Heroic Showdown: one guard hides the others -------------------------------------------------------------------

HEROIC_SHOWDOWN, SYNDROME, CY_BUG = 1876905024679515, 8063684444320327, 3026417329322044
RIFLE_GUARD, SMOKE_GUARD = 3053795370654951, 108161813674962  # same looks; the second throws a smoke grenade


@pytest.mark.parametrize(("tier", "rifles", "bugs"), [(0, 1, 2), (1, 3, 4), (2, 3, 4), (3, 3, 4), (4, 3, 5)])
def test_heroic_showdown_has_one_smoke_guard(game, tier, rifles, bugs):
    """In every stage of the original one guard's first move puts all the others in Stealth, himself left out. The
    event's Syndrome looks for that guard as the battle opens, and its AI has him wait while Syndrome is hidden."""
    cat = ev.catalog(game)
    e = cat.events[HEROIC_SHOWDOWN]
    p = ev.event_enemy_plan(game.gamedata, cat, e, e.tiers[tier])
    assert [Counter(s.content_id for s in w) for w in p.waves] == [
        {SYNDROME: 1, SMOKE_GUARD: 1, RIFLE_GUARD: rifles, CY_BUG: bugs}]


def test_the_smoke_guard_can_throw_his_grenade(game):
    u = script_minions.templates(game.gamedata)[SMOKE_GUARD]
    assert [(a.id, a.ability_type) for a in u.abilities if a.activated][:2] == [(0, 1), (1, 3)]
