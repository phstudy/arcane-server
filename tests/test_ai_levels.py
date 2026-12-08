"""The AI levels (config.ai_level): the toggle, the battle script each level serves, and how a battle's engine-played
side gets its level wherever it runs (a client's served script, the battle server's registration). The battle server's
own handling of a level is tests/test_battle_server.py's; the levels in the original engine are
tests/test_ai_levels_engine.py's."""

from __future__ import annotations

import dataclasses
import re

import pytest

from arcane_server import battle_script, opponents, smart_ai
from arcane_server.app import GAME
from arcane_server.config import AI_LEVELS, load_settings, load_toggles, settings_problems
from arcane_server.proto import serverproto_pb2 as pb

EN = 1661400315776363  # constants.autobattleDefaultAiPlayer


def game(client):
    return client.http.app[GAME]


def at_level(g, level: str, **toggles) -> None:
    g.settings = dataclasses.replace(g.settings, toggles=dataclasses.replace(g.settings.toggles, ai_level=level,
                                                                             **toggles))


def squad(p: pb.Player) -> tuple[list[int], list[int]]:
    units = [u.definition_id for u in sorted(p.unit_inventory, key=lambda u: -u.power_rating)[:5]]
    return units, [s.definition_id for s in p.spell_inventory[:2]]


def test_the_ai_level_takes_only_its_choices_and_defaults_by_profile():
    assert AI_LEVELS == ("original", "ml", "mid", "high")
    assert (load_toggles("single", {}).ai_level, load_toggles("multiplayer", {}).ai_level) == ("mid", "original")
    assert load_toggles("single", {"ARCANE_AI_LEVEL": "high"}).ai_level == "high"
    s = load_settings()
    for name, bad in (("ai_level", "hard"), ("population_growth", "never")):
        broken = dataclasses.replace(s, toggles=dataclasses.replace(s.toggles, **{name: bad}))
        assert any(f"ARCANE_{name.upper()} must be one of" in p for p in settings_problems(broken)), name


def test_a_script_without_the_pve_ais_cases_is_refused():
    with pytest.raises(RuntimeError, match="0 cases for AI 123"):
        smart_ai.remap_ais("case 456:n.nd(new li);", (123,), "_ImitAiPve")
    for case in ("case 4356768517700546:n.nd(new li);", "case 0xf7a7537ddbbc2:x.y(new li);"):  # decimal or hex
        assert "new _ImitAiPve" in smart_ai.remap_ais(case, (4356768517700546,), "_ImitAiPve")
    with pytest.raises(RuntimeError, match="2 cases"):  # one case each, or the factory is not the one expected
        smart_ai.remap_ais("case 4356768517700546:n.nd(new li);case 0xf7a7537ddbbc2:x.y(new li);",
                           (4356768517700546,), "_ImitAiPve")


async def test_the_original_ai_level_serves_what_it_always_has(client):
    """At original the gamedata's version and script are what they were before the levels (the fixed script; no
    level in the version): every client keeps its copy."""
    from arcane_server import served_gamedata

    g = game(client)
    served = served_gamedata.served_gamedata(g, "http://test")
    vec, size = battle_script.script_slot(served.data)
    assert served.data[vec + 4:vec + size] == battle_script.fixed_script(bytes(g.gamedata.raw["battleScript"]))
    at_level(g, "ml")
    assert served_gamedata.served_gamedata(g, "http://test").version != served.version


@pytest.mark.parametrize("level", ["ml", "mid", "high"])
async def test_each_ai_level_serves_its_battle_script(client, level):
    """Above original: ImitAi with the committed model, the PvE enemies' li / oi made _ImitAiPve (En stays: it is the
    human's own AUTO too), and at mid / high the search, high's tries peeking."""
    from arcane_server import served_gamedata

    g = game(client)
    at_level(g, level)
    served = served_gamedata.served_gamedata(g, "http://test").data
    vec, size = battle_script.script_slot(served)
    js = battle_script.decode(bytes(served[vec + 4:vec + size]))
    assert f"case {smart_ai.IMIT_AI_PVE_ID}:" in js and f"case {smart_ai.IMIT_AI_ID}:" in js
    for ai in smart_ai.PVE_ENEMY_AIS:
        assert re.search(rf"case {ai}:[\w$]+\.[\w$]+\(new _ImitAiPve\)", js), ai
    assert re.search(r"case (?:1661400315776363|0x5e708e7a6cd6b):[\w$]+\.[\w$]+\(new En\)", js)
    assert ("__sDecide" in js) == (level != "ml")
    if level != "ml":
        assert f'"peek":{"true" if level == "high" else "false"}' in js


async def test_an_ai_level_script_that_cannot_be_built_fails_the_startup_check(client, monkeypatch):
    from arcane_server import served_gamedata

    g = game(client)
    at_level(g, "ml")
    monkeypatch.setattr(smart_ai, "PVE_ENEMY_AIS", (123456789012345,))
    problems = served_gamedata.client_script_problems(g)
    assert problems and "0 cases for AI 123456789012345" in problems[0]


@pytest.mark.parametrize("level", AI_LEVELS)
async def test_a_battle_server_battle_is_registered_at_the_ai_level(battle_server, client, level):
    """The battle server is told the level (it plays the engine-played side by it: tests/test_battle_server.py): a
    PvP-kind battle, and a browser's battle (its PvE ones too)."""
    g = game(client)
    at_level(g, level)
    target = opponents.population_players()[3]
    units, spells = squad(g.player(client.public_id))
    req = pb.KothChallengeBattleStartRequest(enemy_player_id=target.id, units=units, spells=spells,
                                             leader_unit=units[0])
    await client.web_start("koth_challenge_battle_start", req, pb.KothChallengeBattleStartResponse)
    assert battle_server[-1]["ai_level"] == level
    defender = pb.BattleLib_Bootstrap.FromString(battle_server[-1]["bootstrap"]).players[1]
    assert defender.ai_content_id == EN  # the battle server decides what plays it, by its AI


@pytest.mark.parametrize("level,serve_files,imit", [("original", True, False), ("ml", True, True),
                                                    ("high", True, True), ("mid", False, False)])
async def test_a_client_played_defender_is_at_the_ai_level(client, level, serve_files, imit):
    """A PvP-kind battle the client plays (no battle server; the tournament's practice fight): above original its
    defender plays ImitAi (the served script has it, and the search at mid / high); never when the client patches its
    own gamedata (serve_client_files off: its script knows no ImitAi, a defender on it would play no turn), never the
    attacker (the player's own AUTO)."""
    g = game(client)
    assert not g.settings.battle_server
    at_level(g, level, serve_client_files=serve_files)
    target = opponents.population_players()[3]
    units, spells = squad(g.player(client.public_id))
    res = await client.call("koth_challenge_battle_start", pb.KothChallengeBattleStartRequest(
        enemy_player_id=target.id, units=units, spells=spells, leader_unit=units[1]), pb.KothChallengeBattleStartResponse)
    ais = [p.ai_content_id for p in pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes).players]
    assert ais == [EN, smart_ai.IMIT_AI_ID if imit else EN]
