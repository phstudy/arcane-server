"""AUTO COMPLETE of the towers: whenever the app's own checks let the request go out, the server answers it.

A refused auto complete is invisible on the phone: the app only hides its loading overlay. Players reported "Auto
complete towers does nothing": a tier tapped right after clearing it was refused with "restart the tier". The
functions below model when the app sends each request; every state is reached through the RPCs a player uses.
"""

from __future__ import annotations

import pytest

from arcane_server import scenarios
from arcane_server.game import is_vip, lockable_feature_ids
from arcane_server.handlers import events as ev
from arcane_server.handlers.campaign import XP_ITEM
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

from conftest import tower_squad
from test_events import pin_clocks, tower_time
from test_towers import LANE

B = pb.BattleLib_Bootstrap


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


@pytest.fixture
def cat(game):
    return ev.catalog(game)


# --- when the app sends it ----------------------------------------------------------------------------------------


def event_cost(m: pb.TowerMap) -> int:
    """The price the app checks: the map's auto_complete_cost_count, or when 0 the sum of its nodes'
    entry_cost_count."""
    return int(m.auto_complete_cost_count) or sum(int(n.battle_data.entry_cost_count) for n in m.nodes)


def event_client_sends(m: pb.TowerMap, st: pb.TowerStatus, have: int) -> bool:
    """Event tower AUTO COMPLETE: the button is shown iff TowerMap.auto_complete_enabled and usable iff
    TowerStatus.auto_complete_enabled (else a "complete the tier first" text); then the price is checked (else
    the not-enough-energy message) and the confirm sends tower_event_auto_win. No check of the current floor."""
    return (m.tower_type == pb.TOWER_EVENT and m.auto_complete_enabled and st.auto_complete_enabled
            and have >= event_cost(m))


def standard_client_sends(m: pb.TowerMap, st: pb.TowerStatus, player: pb.Player, vip: bool) -> bool:
    """Towers of Endurance AUTO COMPLETE: shown for a standard tower with VIP_TOWER_INSTANT_BATTLE unlocked; a tap
    needs VIP unlocked (else nothing), VIP status (else the VIP store), a battle won (highest_node_reached > 0, else
    a "win a battle first" text) and current_node < highest_node_reached (else an "already completed" text); then
    the confirm sends tower_auto_win."""
    ids = lockable_feature_ids()

    def unlocked(name: str) -> bool:
        return ids[name] in player.unlocked_features and ids[name] not in player.disabled_features

    return (m.tower_type == pb.STANDARD_TOWER and unlocked("VIP_TOWER_INSTANT_BATTLE") and unlocked("VIP") and vip
            and 0 < st.highest_node_reached and st.current_node < st.highest_node_reached)


# --- driving the towers like a player ---------------------------------------------------------------------------


async def _definition(client, tower_id: int) -> pb.Tower:
    res = await client.call("tower", pb.TowerRequest(towers_def_ids=[tower_id]), pb.TowerResponse)
    return next(t for t in res.towers if t.def_id == tower_id)


async def _status(client, tid: pb.TowerIdentifier) -> pb.TowerStatus:
    res = await client.call("tower_status", pb.TowerStatusRequest(towers=[tid]), pb.TowerStatusResponse)
    (st,) = res.statuses
    return st


async def _win(client, game, tid: pb.TowerIdentifier, event: bool) -> None:
    units = await tower_squad(client, game, tid.tower_id, tid.map_id)
    if event:
        start = await client.call("tower_event_battle_start", pb.TowerEventBattleStartRequest(
            id=tid, units=units, leader_unit=units[0]), pb.TowerEventBattleStartResponse)
    else:
        start = await client.call("tower_battle_start", pb.TowerBattleStartRequest(
            id=tid, units=units, leader_unit=units[0]), pb.TowerBattleStartResponse)
    bs = B.FromString(start.bootstrap_bytes)
    results = [pb.UnitBattleResult(persistent_id=u.persistent_id, is_alive=p.is_human, health_percent=1.0 * p.is_human)
               for p in bs.players for sq in p.squads for u in sq.units]
    if event:
        await client.call("tower_event_battle_end", pb.TowerEventBattleEndRequest(win=True, units=results),
                          pb.TowerEventBattleEndResponse)
    else:
        await client.call("tower_battle_end", pb.TowerBattleEndRequest(win=True, units=results),
                          pb.TowerBattleEndResponse)


def _totals(delta: pb.InventoryDelta) -> dict[int, int]:
    out: dict[int, int] = {}
    for i in delta.items:
        out[i.id] = out.get(i.id, 0) + i.count
    return out


# --- event towers -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("group", LANE)
async def test_event_tower_auto_complete_answers_whenever_the_client_sends_it(client, game, cat, monkeypatch, group):
    """Every tier of every event tower, in each state a player meets: fresh, mid-run, just cleared (the reported
    case), cleared again by AUTO COMPLETE, restarted, restarted and partly replayed. Where the client sends
    tower_event_auto_win it gets every floor's regular loot for the tier's price, and the tier is complete."""
    pin_clocks(monkeypatch, tower_time(cat, group))
    player = game.player(client.public_id)
    (te,) = [t for t in ev.served(cat, ev._now()).tower_events if t.event_group_id == group]
    tower = await _definition(client, te.content_id)
    checked = []
    for m in tower.maps:
        tid = pb.TowerIdentifier(tower_id=te.content_id, map_id=m.id.map_id)
        energy = int(m.auto_complete_cost_id)
        grant_item(player, energy, 20 * event_cost(m))

        async def attempt(state: str) -> None:
            st = await _status(client, tid)
            sends = event_client_sends(m, st, item_count(player, energy))
            checked.append((m.id.map_id, state, sends))
            if not sends:
                return
            before = item_count(player, energy)
            res = await client.call_raw("tower_event_auto_win", pb.TowerEventAutoWinRequest(id=tid))
            assert res.response_code == pb.OK, (m.id.map_id, state, res.response_code)
            delta = _totals(pb.TowerEventAutoWinResponse.FromString(res.payload).inventory_delta)
            regained = sum(r.count_max for n in m.nodes for r in n.battle_data.possible_reward_ranges
                           if r.item_id == energy)
            assert delta[energy] <= -event_cost(m) + regained and item_count(player, energy) == before + delta[energy]
            assert delta.get(te.hud_currency, 0) > 0, (m.id.map_id, state)  # every floor's regular loot
            after = await _status(client, tid)
            assert after.current_node == len(m.nodes) and after.times_completed == st.times_completed + 1
            assert after.auto_complete_enabled

        await attempt("fresh")
        await _win(client, game, tid, event=True)
        await attempt("mid-run")
        for _ in range(len(m.nodes) - 1):
            await _win(client, game, tid, event=True)
        await attempt("just cleared")
        await attempt("auto completed")
        await client.call("refresh_tower", pb.RefreshTowerRequest(id=tid), pb.RefreshTowerResponse)
        await attempt("restarted")
        await client.call("refresh_tower", pb.RefreshTowerRequest(id=tid), pb.RefreshTowerResponse)
        await _win(client, game, tid, event=True)
        await attempt("restarted, partly replayed")
    # the guard model itself: locked before the first clear, open in every state after it
    by_state = {(map_id, state): sends for map_id, state, sends in checked}
    for m in tower.maps:
        assert not by_state[(m.id.map_id, "fresh")] and not by_state[(m.id.map_id, "mid-run")]
        assert all(by_state[(m.id.map_id, s)] for s in ("just cleared", "auto completed", "restarted",
                                                         "restarted, partly replayed"))


# --- Towers of Endurance ------------------------------------------------------------------------------------------


async def test_endurance_auto_complete_answers_whenever_the_client_sends_it(client, game, monkeypatch):
    """Every Towers of Endurance map for a VIP: fresh, mid-run, restarted (accepted before too), restarted and partly
    replayed (refused before: the server wanted node 0), auto won. Where the client sends tower_auto_win it gets the
    loot of the floors from the current one up to the furthest reached, and the map waits for the next restart."""
    t = pin_clocks(monkeypatch, ev._now())
    scenarios.apply(game, client.public_id, "player-level:level=22")  # the towers' level: VIP_TOWER_INSTANT_BATTLE
    player = game.player(client.public_id)
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    checked = []
    for day, m in enumerate(tower.maps):
        pin_clocks(monkeypatch, t + day * 86400)  # one restart a day
        player.vip_expire_timestamp = ev._now() + 30 * 86400
        tid = pb.TowerIdentifier(tower_id=ev.STANDARD_TOWER_ID, map_id=m.id.map_id)

        async def attempt(state: str) -> None:
            st = await _status(client, tid)
            p = game.player(client.public_id)
            sends = standard_client_sends(m, st, p, is_vip(p, ev._now()))
            checked.append((m.id.map_id, state, sends))
            if not sends:
                return
            res = await client.call_raw("tower_auto_win", pb.TowerAutoWinRequest(id=tid))
            assert res.response_code == pb.OK, (m.id.map_id, state, res.response_code)
            got = _totals(pb.TowerAutoWinResponse.FromString(res.payload).inventory_delta)
            floors = m.nodes[st.current_node:st.highest_node_reached]
            want: dict[int, int] = {}
            for n in floors:  # the floors' fixed loot, once each
                for r in n.battle_data.possible_reward_ranges:
                    if (r.guaranteed and r.loot_tag == pb.NONE_aa8b and not r.vip_exclusive and r.item_id != XP_ITEM
                            and r.count_min == r.count_max):
                        want[r.item_id] = want.get(r.item_id, 0) + r.count_min
            assert {k: got.get(k) for k in want} == want, (m.id.map_id, state)
            after = await _status(client, tid)
            assert after.current_node == st.highest_node_reached and after.auto_win_used
            assert not standard_client_sends(m, after, game.player(client.public_id), True)

        await attempt("fresh")
        await _win(client, game, tid, event=False)
        await _win(client, game, tid, event=False)
        await attempt("mid-run")
        await client.call("refresh_tower", pb.RefreshTowerRequest(id=tid), pb.RefreshTowerResponse)
        await _win(client, game, tid, event=False)
        await attempt("restarted, partly replayed")
        pin_clocks(monkeypatch, t + day * 86400 + 86400 // 2 + 86400)  # past the next local midnight
        await client.call("refresh_tower", pb.RefreshTowerRequest(id=tid), pb.RefreshTowerResponse)
        await attempt("restarted")
        await attempt("auto won")
        t += 86400
    by_state = {(map_id, state): sends for map_id, state, sends in checked}
    for m in tower.maps:
        k = m.id.map_id
        assert not by_state[(k, "fresh")] and not by_state[(k, "mid-run")] and not by_state[(k, "auto won")]
        assert by_state[(k, "restarted, partly replayed")] and by_state[(k, "restarted")]


async def test_endurance_scenario_lands_where_the_client_sends_auto_complete(client, game):
    """tower-auto-complete:tower=endurance (scenarios.py): restarted and partly replayed, the client sends."""
    scenarios.apply(game, client.public_id, "tower-auto-complete:tower=endurance")
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    m = tower.maps[0]
    tid = pb.TowerIdentifier(tower_id=ev.STANDARD_TOWER_ID, map_id=m.id.map_id)
    st = await _status(client, tid)
    p = game.player(client.public_id)
    assert (st.current_node, st.highest_node_reached) == (1, 3)
    assert standard_client_sends(m, st, p, is_vip(p, ev._now()))
    res = await client.call("tower_auto_win", pb.TowerAutoWinRequest(id=tid), pb.TowerAutoWinResponse)
    assert res.inventory_delta.items
