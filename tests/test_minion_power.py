"""Power ratings of units without a gamedata row (minions, raid bosses, event bosses) follow the client's formula
(constants.playerPowerRating, as for heroes; 6 gear pieces per completed tier), as measured on the device."""

from __future__ import annotations

import pytest

from arcane_server import battle_bootstrap as bb
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata

pytestmark = pytest.mark.requires_client_data


@pytest.fixture(scope="module")
def gamedata() -> Gamedata:
    return Gamedata(load_settings().gamedata_json)


@pytest.mark.parametrize(("level", "rarity", "gear_tier", "abilities", "power"), [
    (75, 6, 9, [4] * 7, 1148),
    (80, 7, 9, [5] * 7, 1228),
    (73, 5, 8, [3] * 6, 870),
    (55, 3, 5, [1] * 7, 362),
])
def test_minion_power_ratings_follow_the_client_formula(gamedata, level, rarity, gear_tier, abilities, power):
    assert bb.rules_for(gamedata).template_power_rating(level, rarity, gear_tier, abilities) == power
