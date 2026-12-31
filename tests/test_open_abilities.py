"""An ability is open once its character meets the ability's first requirements (gear tier, level). Normal play opens
it as the character is raised; an account that arrives otherwise (an import, an edited save, a snapshot older than an
ability) is brought to the same state when it loads: the client shows such an ability as LOCKED with "COLLECT TOKENS TO
UNLOCK THIS CHARACTER", and ability_upgrade refuses a level 0 ability, so the player could never open it."""

from __future__ import annotations

import pytest
from arcane_server import accounts
from arcane_server.app import GAME
from arcane_server.game import conform_to_client, playable_units
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.unit_stats import rules_for

pytestmark = pytest.mark.requires_client_data

JESSIE = 6799823887600150


def _closed(rules, uid: int, gear_tier: int, levels: list[int]) -> pb.Unit:
    u = rules.new_unit(uid, rarity=7, level=90, gear_tier=gear_tier)
    del u.ability_level[:]
    u.ability_level.extend(levels)
    return rules.refresh(u)


@pytest.mark.parametrize("levels", [[], [0], [1, 0, 1, 0]], ids=["none", "short", "closed"])
async def test_every_character_has_its_earned_abilities_after_loading(server, levels):
    """Every playable character at every gear tier: exactly the abilities a character raised in play has are open,
    and levels already bought stay."""
    gd = server.app[GAME].gamedata
    rules = rules_for(gd)
    for udef in playable_units(gd):
        uid = int(udef["id"])
        for tier in range(1, len(udef["gearTiers"]) + 1):
            p = pb.Player(unit_inventory=[_closed(rules, uid, tier, levels)])
            conform_to_client(gd, p)
            fair = rules.new_unit(uid, rarity=7, level=90, gear_tier=tier)
            want = [max(a, b) for a, b in zip(fair.ability_level, [*levels, *[0] * 20])]
            assert list(p.unit_inventory[0].ability_level)[:len(want)] == want, (udef["nameKey"], tier)
            assert not conform_to_client(gd, p)


async def test_a_stored_and_an_imported_account_can_upgrade_the_ability(client, server):
    """The reported account: Jessie at 7 stars with her gear, her second special closed. Loaded again it is open, in
    what the client gets, and the next level can be bought; an import of the same account has it open too."""
    game = server.app[GAME]
    rules = rules_for(game.gamedata)
    p = game.player(client.public_id)
    others = [u for u in p.unit_inventory if u.definition_id != JESSIE]
    del p.unit_inventory[:]
    p.unit_inventory.extend([*others, _closed(rules, JESSIE, 9, [1, 0, 1, 0])])
    for item in {int(i["itemId"]) for a in rules.unit_def(JESSIE)["abilities"] for lv in a["levels"]
                 for i in (lv.get("recipe") or {}).get("ingredients") or []}:
        p.item_inventory.add(id=item, count=10_000_000)
    game.db.save_player(p)
    stored = pb.Player.FromString(p.SerializeToString())
    game._players.clear()

    got = next(u for u in game.player(client.public_id).unit_inventory if u.definition_id == JESSIE)
    assert list(got.ability_level) == [1, 1, 1, 1]
    res = await client.call("ability_upgrade", pb.AbilityUpgradeRequest(unit_id=JESSIE, ability=3),
                            pb.AbilityUpgradeResponse)
    assert list(res.inventory_delta.units[0].ability_level) == [1, 1, 1, 2]

    accounts.prepare(game.gamedata, stored, 1_700_000_000)
    got = next(u for u in stored.unit_inventory if u.definition_id == JESSIE)
    assert list(got.ability_level) == [1, 1, 1, 1]
