"""The daily Arena Pack and its Friendly Brawls twin (handlers/arena_pack.py), through the real RPCs: the activity the
client's daily pack reads, stars from every battle type that counts, the claim that grants the currency
(OPEN NOW), the hidden store tab the widget buys from, and the reset at the player's day end."""

from __future__ import annotations

from datetime import timedelta

import pytest
import time_machine
from conftest import TEST_NOW, report_token

from arcane_server.app import GAME
from arcane_server.handlers import arena_pack, pvp
from arcane_server.inventory import item_count
from arcane_server.proto import serverproto_pb2 as pb

DAILY_PVP, SOCIAL_DAILY_PVP = 8030963971435510, 7644360227062970  # constants.playerActivities
CURRENCY, SOCIAL_CURRENCY = 6427102085593952, 1398927210216620  # constants.currencyIds
TAB, SOCIAL_TAB = 299144357458144, 6716387690262546  # constants.storeTabs


@pytest.fixture(autouse=True)
def _ladder_only(ladder_opponents):
    return


def game(client):
    return client.http.app[GAME]


def player(client) -> pb.Player:
    return game(client).player(client.public_id)


def activity(client, definition_id: int) -> pb.PlayerActivity | None:
    return next((a for a in player(client).activities if a.definition_id == definition_id), None)


def squad(p: pb.Player) -> tuple[list[int], list[int]]:
    units = [u.definition_id for u in sorted(p.unit_inventory, key=lambda u: -u.power_rating)[:5]]
    return units, [s.definition_id for s in p.spell_inventory[:2]]


async def pvp_battle(client, win: bool, stars: list[int] | None = None) -> pb.MultiplayerBattleResultResponse:
    """A PvP Arena battle; with a battle server (`stars` given) it reports the winner and the engine's stars per
    team, without one the patched client reports the outcome by the id it sends."""
    units, spells = squad(player(client))
    m = await client.call("pvp_find_match", pb.PvpFindMatchRequest(units=units, spells=spells, leader_unit=units[0]),
                          pb.PvpFindMatchResponse)
    reported = m.battle_id
    if stars is not None:
        await client.call("multiplayer_battle_end", pb.MultiplayerBattleEndRequest(
            battle_id=m.battle_id, winning_team_id=0 if win else 1,
            end_battle_auth_token=report_token(game(client), m.battle_id),
            team_results=[pb.MultiplayerBattleTeamResult(team_id=t, star_count=n) for t, n in enumerate(stars)]),
            pb.MultiplayerBattleEndResponse)
    elif not win:
        reported = m.match_id
    return await client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=reported),
                             pb.MultiplayerBattleResultResponse)


async def store_tab(client, tab_id: int) -> pb.StoreTab:
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    return next(t for t in store.tabs if t.id == tab_id)


def test_content_is_consistent(server):
    assert arena_pack.content_problems(server.server.app[GAME]) == []


def test_content_check_says_how_to_fix(server, monkeypatch):
    doc = dict(arena_pack._doc())
    doc["season_tokens"] = {k: v for k, v in doc["season_tokens"].items() if k != "PVP_PEPA_INBOX"}
    monkeypatch.setattr(arena_pack, "_doc", lambda: doc)
    problems = arena_pack.content_problems(server.server.app[GAME])
    assert any("PVP_PEPA_INBOX" in p and "add the tokens" in p and "content/pvp/arena_pack.json" in p for p in problems)


async def test_battle_server_stars_complete_claim_open_and_buy(battle_server, client):
    """locked -> progress from the engine's stars -> complete -> claim (OPEN NOW: the currency) -> buy the pack."""
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    a = activity(client, DAILY_PVP)
    assert a is not None and a.type == pb.DAILY_PVP_ACTIVITY and (a.current_value, a.required_value) == (0, 10)
    assert [(r.id, r.count) for r in a.rewards] == [(CURRENCY, 1)] and a.deep_link_location == 11
    assert item_count(player(client), CURRENCY) == 0
    early = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=DAILY_PVP))
    assert early.response_code == pb.BAD_REQUEST  # the widget alerts NEED_MORE_STARS instead

    await pvp_battle(client, True, [3, 0])
    await pvp_battle(client, False, [1, 3])  # a loss counts the engine's stars of the player's team
    assert activity(client, DAILY_PVP).current_value == 4
    for _ in range(3):
        await pvp_battle(client, True, [3, 1])
    assert activity(client, DAILY_PVP).current_value == 10  # capped at the requirement

    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=DAILY_PVP), pb.ClaimActivityResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(CURRENCY, 1)]
    assert activity(client, DAILY_PVP) is None and item_count(player(client), CURRENCY) == 1  # OPEN NOW
    await pvp_battle(client, True, [3, 0])  # nothing left to count today
    assert activity(client, DAILY_PVP) is None

    tab = await store_tab(client, TAB)
    assert tab.hidden and len(tab.items) == 1
    pack = tab.items[0]
    assert (pack.cost.item_id, pack.cost.count) == (CURRENCY, 1) and pack.name_key == "STORE_ITEM_DAILY_PVP_REWARD_NAME"
    contents = [(c.item_id, c.count_min) for c in pack.item_counts]
    assert all(c.guaranteed and c.count_min == c.count_max for c in pack.item_counts)
    tokens = arena_pack.season_tokens(game(client).gamedata, arena_pack._now())
    assert contents == [(13, 10000)] + [(t, 1) for t in tokens] and tokens

    gold, have = item_count(player(client), 13), {t: item_count(player(client), t) for t in tokens}
    bought = await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id, cost_item_id=CURRENCY),
                               pb.BuyStoreItemResponse)
    assert (CURRENCY, -1) in [(i.id, i.count) for i in bought.inventory_delta.items]
    assert item_count(player(client), CURRENCY) == 0 and item_count(player(client), 13) == gold + 10000
    assert all(item_count(player(client), t) == have[t] + 1 for t in tokens)
    again = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id, cost_item_id=CURRENCY))
    assert again.response_code == pb.BAD_REQUEST  # locked again until tomorrow's activity is done


async def test_resets_at_the_players_day_end(battle_server, client):
    await pvp_battle(client, True, [3, 0])
    assert activity(client, DAILY_PVP).current_value == 3
    day_end = player(client).day_end_timestamp
    with time_machine.travel(TEST_NOW + timedelta(days=1), tick=False):
        await pvp_battle(client, True, [2, 0])
        a = activity(client, DAILY_PVP)
        assert a.current_value == 2 and player(client).day_end_timestamp > day_end  # a fresh one: yesterday's 3 gone
    with time_machine.travel(TEST_NOW + timedelta(days=2), tick=False):
        for _ in range(4):
            await pvp_battle(client, True, [3, 0])
        await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=DAILY_PVP), pb.ClaimActivityResponse)
        assert activity(client, DAILY_PVP) is None
        await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
        assert activity(client, DAILY_PVP) is None  # once a day: not handed out again the same day
    with time_machine.travel(TEST_NOW + timedelta(days=3), tick=False):
        await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
        assert activity(client, DAILY_PVP).current_value == 0


async def test_local_battles_count_three_stars_a_win_none_a_loss(client):
    await pvp_battle(client, True)
    await pvp_battle(client, False)
    assert activity(client, DAILY_PVP).current_value == arena_pack.WIN_STARS + arena_pack.LOSS_STARS == 3


async def test_tournament_battles_do_not_count(client):
    lobby = await client.call("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
    units, spells = squad(player(client))
    opp = lobby.opponents[0]
    res = await client.call("koth_battle_start", pb.KothBattleStartRequest(
        opponent_id=opp.profile.id, units=units, spells=spells, leader_unit=units[0], opponent_rank=opp.rank,
        opponent_squad_units=[u.definition_id for u in opp.units]), pb.KothBattleStartResponse)
    await client.call("koth_battle_result", pb.KothBattleResultRequest(battle_id=res.battle_id), pb.KothBattleResultResponse)
    assert activity(client, DAILY_PVP).current_value == 0


async def test_friendly_brawls_fill_the_social_twin(client):
    from test_social_pvp import a_friend, invite, match

    friend = await a_friend(client)
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    a = activity(client, SOCIAL_DAILY_PVP)
    assert a.type == pb.DAILY_SOCIAL_PVP_ACTIVITY and [(r.id, r.count) for r in a.rewards] == [(SOCIAL_CURRENCY, 1)]
    for _ in range(4):
        res = await match(client, (await invite(client, friend.profile.id)).challenge_id)
        await client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=res.battle_id),
                          pb.MultiplayerBattleResultResponse)
    assert activity(client, SOCIAL_DAILY_PVP).current_value == 10
    assert activity(client, DAILY_PVP).current_value == 0  # brawls are not Arena battles
    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=SOCIAL_DAILY_PVP), pb.ClaimActivityResponse)
    assert item_count(player(client), SOCIAL_CURRENCY) == 1
    pack = (await store_tab(client, SOCIAL_TAB)).items[0]
    assert pack.name_key == "STORE_ITEM_SOCIAL_PVP_REWARD_NAME" and pack.cost.item_id == SOCIAL_CURRENCY
    gold = item_count(player(client), 13)
    await client.call("buy_store_item", pb.BuyStoreItemRequest(store_item_id=pack.id, cost_item_id=SOCIAL_CURRENCY),
                      pb.BuyStoreItemResponse)
    assert item_count(player(client), SOCIAL_CURRENCY) == 0 and item_count(player(client), 13) == gold + 10000


async def test_sorcery_surge_does_not_multiply_the_pack_currency(battle_server, client):
    p = player(client)
    p.quest_reward_multiplier, p.quest_reward_multiplier_expiry = 3, arena_pack._now() + 86400
    game(client).save(client.public_id)
    for _ in range(4):
        await pvp_battle(client, True, [3, 0])
    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=DAILY_PVP), pb.ClaimActivityResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(CURRENCY, 1)]


def test_battle_stars_prefers_the_engines_rating():
    b = pvp.PendingBattle("pvp", "me", "them", "tok", team=1, stars=[3, 2])
    assert arena_pack.battle_stars(b, won=False) == 2
    assert arena_pack.battle_stars(pvp.PendingBattle("pvp", "me", "them", "tok"), won=True) == arena_pack.WIN_STARS


def test_every_pvp_season_has_pack_tokens_from_its_mail(server):
    gd = server.server.app[GAME].gamedata
    for i in range(len(gd.table("pvpSeason"))):
        row = pvp.season_row(gd, i)
        tokens = arena_pack.season_tokens(gd, pvp.season_bounds(i)[0])
        prefix = pvp.SEASON_MAIL_OF_ROW.get(int(row["id"]))
        if prefix == "PVP_PEPA_INBOX":
            assert tokens == [5145963959784111]  # "open the PvP pack to earn The Claw Tokens"
        assert tokens


@pytest.fixture
def in_a_showdown_round(monkeypatch):
    import time

    from arcane_server import clock
    from arcane_server.handlers import summoner_showdown as ss

    c = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c)
    clock.install(c)


async def test_summoner_showdown_battles_count_like_arena_battles(in_a_showdown_round, client):
    """LTA_INFO_BODY: "Battles in Summoner Showdown events will progress the player towards unlocking their ARENA PACK
    in the same manner as normal PVP Arena battles"."""
    from test_summoner_showdown import join, ready, squad as lta_squad, start

    r = ready(client)
    await join(client, r)
    units, spells = lta_squad(client, r)
    started = await start(client, r, units, spells)
    await client.call("limited_time_arena_battle_result", pb.LimitedTimeArenaBattleResultRequest(
        battle_id=started.battle_id), pb.LimitedTimeArenaBattleResultResponse)
    assert activity(client, DAILY_PVP).current_value == arena_pack.WIN_STARS


async def test_find_shows_the_pack_with_its_art_outside_a_takeover(client):
    """The FIND row needs a picture: a takeover's art (test_live_content) or else the pack's own."""
    found = await client.call("item_find", pb.ItemFindRequest(item_id=13), pb.ItemFindResponse)
    assert found.pvp_pack and found.pvp_pack_asset == arena_pack.PACK_ART


async def test_the_store_opens_on_a_tab_the_player_can_see(client):
    """The client sorts the tabs by sort order and opens the store on the first, hidden or not (StoreData..ctor):
    every hidden tab (the packs', reached only through their widget) must sort after every visible one."""
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    hidden = [t.sort_order for t in store.tabs if t.hidden]
    assert hidden and min(hidden) > max(t.sort_order for t in store.tabs if not t.hidden)
