"""AUTO COMPLETE of the towers: whenever the app's own checks let the request go out, the server answers it.

A refused auto complete is invisible on the phone: the app only hides its loading overlay. Players reported "Auto
complete towers does nothing": a tier tapped right after clearing it was refused with "restart the tier". The
functions below model when the app sends each request; every state is reached through the RPCs a player uses.

After a Towers of Endurance auto complete below the top floor, BATTLE must not lead to a refusal either: players got
"Bad request" because the floor kept no enemies, so the app offered BATTLE instead of its own "restart the tower"
message (standard_client_offers_battle).
"""

from __future__ import annotations

from types import SimpleNamespace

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


def floor_previews(m: pb.TowerMap, st: pb.TowerStatus) -> list[pb.UnitBattleState]:
    """The enemy previews the app shows for the current floor: the enemy states whose definition is one of the
    floor's possible enemies."""
    kinds = {int(e.content_id) for e in m.nodes[st.current_node].battle_data.possible_enemies}
    return [s for s in st.unit_states if s.is_enemy and s.definition_id in kinds]


def standard_client_offers_battle(m: pb.TowerMap, st: pb.TowerStatus) -> bool:
    """Towers of Endurance BATTLE on the current floor. With enemy previews, the floor panel greys BATTLE out when
    auto_win_used ("AUTO WIN COMPLETE. PLEASE RESTART THE TOWER TO CONTINUE."); with none, the plain panel offers it
    (it checks only the squad rule and defeated heroes, never auto_win_used)."""
    if st.current_node >= len(m.nodes):
        return False
    return not (floor_previews(m, st) and st.auto_win_used)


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


async def _battle_check(client, game, m: pb.TowerMap, tid: pb.TowerIdentifier, where) -> pb.TowerStatus:
    """After an auto complete: the app does not offer BATTLE below the top floor (it shows the floor's enemies and
    its own restart message), and the server refuses the start a client would send anyway."""
    st = await _status(client, tid)
    if st.current_node < len(m.nodes):
        assert floor_previews(m, st), where
    assert not standard_client_offers_battle(m, st), where
    if st.current_node < len(m.nodes):
        units = await tower_squad(client, game, tid.tower_id, tid.map_id)
        res = await client.call_raw("tower_battle_start", pb.TowerBattleStartRequest(
            id=tid, units=units, leader_unit=units[0]))
        assert res.response_code == pb.BAD_REQUEST, where
    return st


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
            after = await _battle_check(client, game, m, tid, (m.id.map_id, state))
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


async def test_endurance_auto_complete_up_to_the_last_floor_and_the_top(client, game, monkeypatch):
    """Every Towers of Endurance map auto completed up to its last floor (the furthest stop below the top) and up to
    the top: below the top the app greys BATTLE out on that floor; at the top the map is complete. Before a restart,
    and after it the floors can be climbed again."""
    t = pin_clocks(monkeypatch, ev._now())
    scenarios.apply(game, client.public_id, "player-level:level=22")
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    days = 0

    async def restart(tid: pb.TowerIdentifier) -> None:  # one restart a day
        nonlocal days
        days += 1
        pin_clocks(monkeypatch, t + days * 86400)
        game.player(client.public_id).vip_expire_timestamp = ev._now() + 30 * 86400
        await client.call("refresh_tower", pb.RefreshTowerRequest(id=tid), pb.RefreshTowerResponse)

    for m in tower.maps:
        tid = pb.TowerIdentifier(tower_id=ev.STANDARD_TOWER_ID, map_id=m.id.map_id)
        last = len(m.nodes) - 1
        for stop in (last, len(m.nodes)):
            await restart(tid)
            for _ in range(stop):
                await _win(client, game, tid, event=False)
            await restart(tid)
            st = await _status(client, tid)
            assert st.highest_node_reached == stop, (m.id.map_id, stop)
            await client.call("tower_auto_win", pb.TowerAutoWinRequest(id=tid), pb.TowerAutoWinResponse)
            after = await _battle_check(client, game, m, tid, (m.id.map_id, stop))
            assert after.current_node == stop and after.auto_win_used


async def test_endurance_save_auto_won_without_floor_enemies_loads_them(client, game, monkeypatch):
    """A map auto won below its top before the fix was stored without its floor's enemies: it loads with them, so
    the app shows its restart message instead of BATTLE."""
    pin_clocks(monkeypatch, ev._now())
    scenarios.apply(game, client.public_id, "tower-auto-complete:tower=endurance")
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    m = tower.maps[0]
    tid = pb.TowerIdentifier(tower_id=ev.STANDARD_TOWER_ID, map_id=m.id.map_id)
    await client.call("tower_auto_win", pb.TowerAutoWinRequest(id=tid), pb.TowerAutoWinResponse)
    owner = SimpleNamespace(game=game, public_id=client.public_id)  # what the event store reads of a session
    key = f"tw:{ev.STANDARD_TOWER_ID}:{m.id.map_id}"
    window, data = ev._load(owner, key)
    st = pb.TowerStatus.FromString(data)
    del st.unit_states[:]  # what the auto win stored before
    ev._store(owner, key, window, st.SerializeToString())
    loaded = await _battle_check(client, game, m, tid, "old save")
    assert loaded.current_node == 3 and loaded.auto_win_used


async def test_every_endurance_floor_shows_its_enemies(client, game):
    """The floor's enemy states the server stores match the app's previews of that floor on every floor of every
    map: the restart message depends on them."""
    gd = game.gamedata
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    for m in tower.maps:
        for i in range(len(m.nodes)):
            st = pb.TowerStatus(current_node=i, unit_states=ev._enemy_states(gd, m, i))
            assert floor_previews(m, st), (m.id.map_id, i)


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
