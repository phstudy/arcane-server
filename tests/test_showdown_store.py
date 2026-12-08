"""The Summoner Showdown store: the season's character packs (showdown_store.py)."""

from __future__ import annotations

import importlib.util
import json

import pytest

from arcane_server import clock
from arcane_server.app import GAME
from arcane_server.config import PROJECT_ROOT
from arcane_server.handlers import inbox_store
from arcane_server.handlers import showdown_store as sst
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.requires_client_data  # reads the localization directly


@pytest.fixture(autouse=True)
def _in_a_round(monkeypatch):
    """Inside the first round of the official calendar (as test_summoner_showdown.py)."""
    import time

    c = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c)
    clock.install(c)


def _game(client):
    return client.http.app[GAME]


def _player(client) -> pb.Player:
    return _game(client).player(client.public_id)


async def _tab(client) -> pb.StoreTab | None:
    res = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    return next((t for t in res.tabs if t.id == sst.tab_id(_game(client))), None)


def test_store_packs_file_is_what_the_tool_builds():
    spec = importlib.util.spec_from_file_location("showdown_store_packs", PROJECT_ROOT / "tools/showdown_store_packs.py")
    assert spec is not None and spec.loader is not None
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    assert json.loads(sst.CONTENT.read_text(encoding="utf-8")) == tool.build()


def test_content_is_consistent(client):
    assert sst.content_problems(_game(client)) == []


async def test_the_season_packs_are_on_sale_from_level_30(client):
    """The lobby's store button opens the round's store tab: the season's roster packs, the round's highest bonus
    characters first, each 10 tokens for 900 gems, 5 a season, until the season ends."""
    game = _game(client)
    p = _player(client)
    p.level = ss.UNLOCK_LEVEL - 1
    assert await _tab(client) is None
    p.level = ss.UNLOCK_LEVEL
    tab = await _tab(client)
    r = ss.active_round(game.settings.toggles, ss._now())
    assert tab is not None and tab.name_key == "LTA_STORE_TITLE"
    assert sst.tab_id(game) in ss.arena(game, r).store_tabs  # the tab the lobby's button opens
    roster = [u for u in r.season().units if u in sst._by_unit()]
    units = [sst._by_id()[it.id].unit for it in tab.items]
    assert sorted(units) == sorted(roster)
    top = max(b.points for b in r.rules().bonus)
    first = {u for b in r.rules().bonus if b.points == top for u in b.units} & set(roster)
    assert set(units[:len(first)]) == first
    end = clock.to_real(ss.season_bounds(game.settings.toggles, r.season_index)[1])  # served in real time
    for it in tab.items:
        token = int(game.gamedata.by_id("unit")[sst._by_id()[it.id].unit]["promotionMaterial"])
        assert [(c.item_id, c.count_min, c.count_max) for c in it.item_counts] == [(token, 10, 10)]
        assert (it.cost.item_id, it.cost.count, it.expiry) == (inbox_store.GEMS, 900, end)
        assert [(d.count, d.remaining_purchases) for d in it.purchase_limits.purchase_data] == [(0, 5)]


async def test_buying_a_pack_grants_its_tokens_five_times_a_season(client):
    p = _player(client)
    p.level = ss.UNLOCK_LEVEL
    it = (await _tab(client)).items[0]
    token = it.item_counts[0].item_id
    grant_item(p, inbox_store.GEMS, 6 * 900)
    gems, tokens = item_count(p, inbox_store.GEMS), item_count(p, token)
    for n in range(1, 6):
        res = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id, cost_item_id=inbox_store.GEMS),
                                pb.BuyStoreItemResponse)
        assert [(d.count, d.remaining_purchases) for d in res.purchase_limits.purchase_data] == [(n, 5)]
    assert item_count(p, inbox_store.GEMS) == gems - 5 * 900 and item_count(p, token) == tokens + 50
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id,
                                                                             cost_item_id=inbox_store.GEMS))
    assert again.response_code == pb.BAD_REQUEST
    left = next(x for x in (await _tab(client)).items if x.id == it.id)
    assert [(d.count, d.remaining_purchases) for d in left.purchase_limits.purchase_data] == [(5, 5)]


def test_no_store_between_seasons(client):
    """From a season's end to the next one's preview day the store is closed (the lobby has no store button)."""
    game = _game(client)
    toggles = game.settings.toggles
    season = ss.active_round(toggles, ss._now()).season_index
    start, end = ss.season_bounds(toggles, season)
    following, _ = ss.season_bounds(toggles, season + 1)
    assert sst.sale(game, start - ss.PREVIEW_S) == (season, start - ss.PREVIEW_S, end)
    assert sst.sale(game, end - 1)[0] == season
    assert end < following - ss.PREVIEW_S  # the calendar leaves a gap
    assert sst.sale(game, end) is None and sst.sale(game, following - ss.PREVIEW_S - 1) is None
    assert sst.sale(game, following - ss.PREVIEW_S)[0] == season + 1
