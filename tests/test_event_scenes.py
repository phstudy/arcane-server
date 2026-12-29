"""Where each event is fought: its battleground, its boss's intro and the camera's entry, as the videos show them."""

from __future__ import annotations

import pytest

from arcane_server.handlers import events as ev
from arcane_server.proto import serverproto_pb2 as pb

DEFAULT_INTRO = "cin_boss_default/boss_default"

# event -> (battleground, boss intro or None: the default one, camera entry or None: the default one)
SCENES = {
    4014865103971579: ("env_downtown_area_03", "boss_buzz_zurg", None),  # Intergalactic Rune Rumble
    1876905024679515: ("env_downtown_area_02", None, None),  # Heroic Showdown
    4179587105432432: ("env_syndromes_lair", None, "intro_cinematic_syndromes_lair"),  # Security Breach
    312475709934296: ("env_syndromes_lair", None, "intro_cinematic_syndromes_lair"),  # Flight or Fight
    1156881387706621: ("env_syndromes_lair", "boss_syndrome_syndromes_lair", "intro_cinematic_syndromes_lair"),  # Supervillain Scuffle
    2888864911071481: ("env_aladdin_arena_02", "boss_aladdin_arena_02", None),  # Treasure Room
    1180288022434680: ("env_aladdin_arena_02", "boss_aladdin_arena_02", None),  # The Diamond in the Rough
    5690402817139380: ("env_aladdin_arena_03", "boss_aladdin_arena_03", None),  # The Guardian Lair
    824459308071843: ("env_aladdin_arena_04", "boss_aladdin_arena_04", None),  # Lamp Chamber
    6509295448613065: ("env_kakamora_raft", None, None),  # Raft Rumble
    7092802954430213: ("env_kakamora_raft", None, None),  # Kakamora Chief
    4816291935296672: ("env_ahtohallan_room", None, None),  # Into the Unknown
    2120263135446269: ("env_ahtohallan_room", None, None),  # its Prestige
    1292335089535788: ("env_medieval_area_09", None, None),  # Spectral Standoff
    6211230930835237: ("env_viliantines_arena", None, None),  # The Queen's Clash
    3235322655256470: ("env_haunted_forest", None, None),  # Sally's Potent Potions
    2176798730995631: ("env_island_area_01", None, None),  # Coastal Conflict
    4813965651358762: ("env_ravens_point", None, None),  # Raven's Point Rumble
    5284501609403483: ("env_ravens_point", None, None),  # Pixie Dusters Party
    6355153775885394: ("env_ravens_point", None, None),  # Trash Clash
    4688457517263730: ("env_downtown_area_01", None, None),  # Gizmo's Tech Training
    36350177853162: ("env_downtown_area_03", None, None),  # Microbot Mania
    2021033000000002: ("env_downtown_area_03", None, None),  # Rescue Rangers: Chip
    2021033000000003: ("env_downtown_area_03", None, None),  # Dale
    2021033000000004: ("env_downtown_area_03", None, None),  # Gadget
    7183181787773297: ("env_scars_lair_area_02", None, None),  # The Vile Cavern
    2941832011120001: ("env_scars_lair_area_01", None, None),  # The Boneyard
    4114142567709716: ("env_scars_lair_area_03", "boss_scar_scars_lair", None),  # The Final Showdown
    7131609029447898: ("env_antique_shop_area_01", "boss_gabby_antique_shop", None),  # Let's Be Friends
    4440754481351241: ("env_antique_shop_area_02", None, None),  # No Strings Attached
    7670222639716126: ("env_antique_shop_area_02", None, None),  # Playtime's Over
    5800584658935857: ("env_day_care", "boss_buzz_jessie", None),  # Playdate Peril
    8291726777460352: ("env_day_care", "boss_buzz_jessie", None),  # Sunnyside Skirmish
    2021021100000002: ("env_medieval_area_02", None, None),  # Mother Knows Best
}


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


@pytest.mark.parametrize("event", SCENES)
def test_every_stage_is_fought_in_its_own_scene(game, event):
    scene, intro, entry = SCENES[event]
    cat = ev.catalog(game)
    e = cat.events[event]
    bosses = 0
    for t, tier in enumerate(e.tiers):
        plan = ev.event_enemy_plan(game.gamedata, cat, e, tier)
        bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), plan, 1, [], [], 0, seed=1)
        ev.apply_battle_env(bs, cat.event_battle_envs.get(event, {}) | cat.tier_battle_envs.get((event, t), {}))
        assert [list(x.prefabs) for x in (bs.environment, *bs.environments)] == \
            [[f"{scene}/{scene}"]] * (1 + len(bs.environments))
        shown = {enc.cinematic for x in (bs.environment, *bs.environments) for enc in x.map.encounters} - {""}
        assert shown <= {f"cin_{intro}/{intro}" if intro else DEFAULT_INTRO}
        bosses += len(shown)
        assert bs.intro_cinematic_override == (f"cin_{entry}/{entry}" if entry else "")
    if intro:  # an intro of its own is there to be seen
        assert bosses


# --- two villains: the intro shows one, then the other behind him, whom its second line names ------------------------

RUNE_RUMBLE, PLAYDATE_PERIL, SUNNYSIDE_SKIRMISH = 4014865103971579, 5800584658935857, 8291726777460352
FRONT, BEHIND = 5, 2  # spawn points: the middle of the front row, and the one in the back row his intro looks at
ENGINE_ORDER = (5, 9, 1, 6, 2)  # the spawn points the engine gives the first five enemies of a wave

PAIRS = {  # event -> (the first one, his name, the intro's second line, the one behind him)
    RUNE_RUMBLE: (5217059940040723, "BUZZ_LIGHTYEAR_INTERGALACTIC_UNIT_NAME", "BUZZLIGHTYEARINTERGALACTICSORC_SUBTITLE",
                  4234654631076577),
    PLAYDATE_PERIL: (7758152886600296, "BUZZLIGHTYEAR_UNIT_NAME", "BUZZLIGHTYEAREVENT_SUBTITLE", 4879121793058316),
    SUNNYSIDE_SKIRMISH: (5641074283249989, "BO_PEEP_UNIT_NAME", "BOPEEPEVENT_SUBTITLE", 4184982506958081),
}


@pytest.mark.parametrize("event", PAIRS)
def test_two_villains_stand_where_their_intro_looks(game, event):
    first, name, second_line, second = PAIRS[event]
    cat = ev.catalog(game)
    e = cat.events[event]
    for tier in e.tiers:
        bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), ev.event_enemy_plan(game.gamedata, cat, e, tier),
                                1, [], [], 0, seed=1)
        units = [u for p in bs.players for sq in p.squads for u in sq.units]
        places = {u.definition_id: (u.override_spawn_index, u.is_primary_cinematics_unit, u.subtitle_key) for u in units
                  if u.override_spawn_index or u.is_primary_cinematics_unit or u.subtitle_key}
        assert places == {first: (FRONT, True, second_line), second: (BEHIND, False, "")}
        assert {u.name_key for u in units if u.definition_id == first} == {name}
        enemies = next(p for p in bs.players if not p.is_human).squads[0].units
        others = [spot for u, spot in zip(enemies, ENGINE_ORDER) if not u.override_spawn_index]
        assert not {FRONT, BEHIND} & set(others)  # nobody else is sent to the two villains' places


def test_the_rune_rumble_buzz_wears_the_intergalactic_suit(game):
    cat = ev.catalog(game)
    e = cat.events[RUNE_RUMBLE]
    plan = ev.event_enemy_plan(game.gamedata, cat, e, e.tiers[0])
    bs = ev.event_bootstrap(game.gamedata, pb.Player(level=20), plan, 1, [], [], 0, seed=1)
    buzz = next(u for p in bs.players for sq in p.squads for u in sq.units if u.definition_id == PAIRS[RUNE_RUMBLE][0])
    assert buzz.asset_id == "unit_buzz_intergalactic/u_buzz_intergalactic"
