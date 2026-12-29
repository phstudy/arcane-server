"""The Sensational Six: Part 1 ("<hero> vs <villain>"): who stands on the enemy side when each stage opens."""

from __future__ import annotations

from collections import Counter

import pytest

from arcane_server.handlers import events as ev
from arcane_server.proto import serverproto_pb2 as pb

DAISY_VS_JAFAR, GOOFY_VS_SCAR, DONALD_VS_HADES = 1284646027873280, 5294044306083562, 5209236775002059
JAFAR, SCAR, HADES = 221403608613517, 8435117305040257, 5559371775396751
COBRA, GUARDIAN = 1494696548715032, 3267254572192500  # Vicious Cobra, Menacing Cave Guardian
SKULL, HYENA, BONE = 3524431964886272, 8992628868600459, 8504390825460539  # Bone Skull Hyena, Hyena, one with a bone
STEEL = 5411986143930567  # Steel Clan robot

LINE_UPS = {
    (DAISY_VS_JAFAR, 0): {JAFAR: 1, COBRA: 2, GUARDIAN: 2},
    (DAISY_VS_JAFAR, 1): {JAFAR: 1, COBRA: 2, GUARDIAN: 2},
    (DAISY_VS_JAFAR, 2): {JAFAR: 1, COBRA: 2, GUARDIAN: 3},
    (DAISY_VS_JAFAR, 3): {JAFAR: 1, COBRA: 3, GUARDIAN: 3},
    (DAISY_VS_JAFAR, 4): {JAFAR: 1, COBRA: 3, GUARDIAN: 4},
    (DAISY_VS_JAFAR, 5): {JAFAR: 1, COBRA: 3, GUARDIAN: 4},
    (GOOFY_VS_SCAR, 0): {SCAR: 1, SKULL: 2, HYENA: 1, BONE: 1},
    (GOOFY_VS_SCAR, 1): {SCAR: 1, SKULL: 2, HYENA: 1, BONE: 1},
    (GOOFY_VS_SCAR, 3): {SCAR: 1, SKULL: 2, HYENA: 2, BONE: 1},
    (DONALD_VS_HADES, 0): {HADES: 1, STEEL: 2},
    (DONALD_VS_HADES, 1): {HADES: 1, STEEL: 2},
}
# stages nobody filmed: the nearest known stage's line-up (the lower one on a tie)
NEAREST = {(DAISY_VS_JAFAR, 6): 5, (DAISY_VS_JAFAR, 7): 5, (DAISY_VS_JAFAR, 8): 5,
           (GOOFY_VS_SCAR, 2): 1, **{(GOOFY_VS_SCAR, t): 3 for t in (4, 5, 6, 7)},
           **{(DONALD_VS_HADES, t): 1 for t in (2, 3, 4, 5, 6)}}


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


def plan(game, event: int, tier: int) -> ev.EnemyPlan:
    cat = ev.catalog(game)
    e = cat.events[event]
    return ev.event_enemy_plan(game.gamedata, cat, e, e.tiers[tier])


def test_every_stage_is_listed(game):
    cat = ev.catalog(game)
    assert {(c, i) for c in (DAISY_VS_JAFAR, GOOFY_VS_SCAR, DONALD_VS_HADES)
            for i in range(len(cat.events[c].tiers))} == set(LINE_UPS) | set(NEAREST)


@pytest.mark.parametrize(("event", "tier"), [*LINE_UPS, *NEAREST])
def test_opening_line_up(game, event, tier):
    p = plan(game, event, tier)
    assert p.source == ("video" if (event, tier) in LINE_UPS else "sibling")
    assert len(p.waves) == 1
    known = LINE_UPS.get((event, tier)) or LINE_UPS[event, NEAREST[event, tier]]
    assert Counter(s.content_id for s in p.waves[0]) == known
    assert [s.content_id for s in p.waves[0] if s.boss] == [next(iter(known))]  # the villain alone is the boss


# --- the villains fight by their own AI ---------------------------------------------------------------------------


def test_villains_fight_by_their_own_ai(game):
    """Jafar, Scar and Hades each have an AI of their own that casts in a fixed order; every other event keeps the
    common one."""
    own = {c: plan(game, c, 0).ai for c in (DAISY_VS_JAFAR, GOOFY_VS_SCAR, DONALD_VS_HADES)}
    assert own == {DAISY_VS_JAFAR: 497159177986233, GOOFY_VS_SCAR: 2212734168791121, DONALD_VS_HADES: 3256869712979831}
    cat = ev.catalog(game)
    assert {plan(game, c, 0).ai for c, e in cat.events.items() if c not in own and len(e.tiers)} == {ev.EVENT_AI}
    bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), plan(game, DONALD_VS_HADES, 0), 1, [], [], 0, seed=1)
    assert [p.ai_content_id for p in bs.players if not p.is_human] == [own[DONALD_VS_HADES]]


def test_hades_can_cast_his_summon(game):
    """His AI opens with ability 4, the two imps: sent as a passive it was never cast, and the AI would wait for it."""
    p = plan(game, DONALD_VS_HADES, 0)
    bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), p, 1, [], [], 0, seed=1)
    hades = next(u for q in bs.players for sq in q.squads for u in sq.units if u.definition_id == HADES)
    summon = next(a for a in hades.abilities if a.id == 4)
    assert (summon.ability_type, summon.activated, summon.add_unit.definition_id) == (3, True, 7571174340397587)
