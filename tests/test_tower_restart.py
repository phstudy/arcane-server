"""Tower RESTART (refresh_tower) as the game describes it.

Tower event: the game's own warning says restarting resets progress for every tier of the event and that
first-time rewards do not reset. Both restart buttons send one refresh_tower with the tier's id; after it the app
forgets its status of every tier of that tower and reads them all back with get_scheduled_events (then tower_status
for the tier it opens). AUTO COMPLETE stays lit on a tier cleared earlier in the run while the player climbs again.

Towers of Endurance: the one map restarts, once per local day.
"""

from __future__ import annotations

import pytest

from arcane_server.handlers import events as ev
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

from conftest import tower_squad
from test_events import pin_clocks, tower_time
from test_tower_auto_complete import _definition, _status, _totals, event_cost
from test_towers import LANE

B = pb.BattleLib_Bootstrap

# Every TowerStatus field, decided for a restart (tests fail on a field nobody decided).
KEPT = {"id", "times_completed", "highest_node_reached", "claimed_progression_loot"}
RESET = {"current_node", "unit_states", "auto_win_used", "refresh_timestamp"}  # refresh_timestamp: Endurance sets it
DERIVED = {"auto_complete_enabled"}  # times_completed > 0 and the map offers AUTO COMPLETE


@pytest.fixture
def game(server):
    from arcane_server.app import GAME

    return server.server.app[GAME]


@pytest.fixture
def cat(game):
    return ev.catalog(game)


def test_every_tower_status_field_is_decided():
    fields = {f.name for f in pb.TowerStatus.DESCRIPTOR.fields}
    assert KEPT | RESET | DERIVED == fields and not (KEPT & RESET or KEPT & DERIVED or RESET & DERIVED), (
        "a TowerStatus field is new or decided twice: say in tests/test_tower_restart.py (and events._restarted_status) "
        "whether a restart keeps, resets or derives it")


def _first_time_only(node: pb.TowerNode) -> set[int]:
    """Items a floor gives only on its first-time win (FIRST_TIME_REWARD ranges, no repeat range of the same item)."""
    ranges = node.battle_data.possible_reward_ranges
    first = {r.item_id for r in ranges if r.loot_tag == pb.FIRST_TIME_REWARD}
    return first - {r.item_id for r in ranges if r.loot_tag != pb.FIRST_TIME_REWARD}


async def _win(client, game, tid: pb.TowerIdentifier, standard: bool, hurt: bool = False) -> tuple[B, dict[int, int]]:
    """Win the map's current floor. `hurt`: the first hero falls and the second ends at 40% health."""
    units = await tower_squad(client, game, tid.tower_id, tid.map_id)
    kind = "tower" if standard else "tower_event"
    req = (pb.TowerBattleStartRequest if standard else pb.TowerEventBattleStartRequest)(
        id=tid, units=units, leader_unit=units[0])
    start = await client.call(f"{kind}_battle_start", req,
                              pb.TowerBattleStartResponse if standard else pb.TowerEventBattleStartResponse)
    bs = B.FromString(start.bootstrap_bytes)
    results = []
    for p in bs.players:
        for sq in p.squads:
            for k, u in enumerate(sq.units):
                alive, health = p.is_human, 1.0 * p.is_human
                if p.is_human and hurt and k < 2:
                    alive, health = (False, 0.0) if k == 0 else (True, 0.4)
                results.append(pb.UnitBattleResult(persistent_id=u.persistent_id, is_alive=alive, health_percent=health))
    end_req = (pb.TowerBattleEndRequest if standard else pb.TowerEventBattleEndRequest)(win=True, units=results)
    end = await client.call(f"{kind}_battle_end", end_req,
                            pb.TowerBattleEndResponse if standard else pb.TowerEventBattleEndResponse)
    return bs, _totals(end.inventory_delta)


def _fresh_enemies(st: pb.TowerStatus) -> list[tuple[int, bool, bool, float]]:
    return [(s.definition_id, s.is_enemy, s.is_alive, s.health_percent) for s in st.unit_states]


@pytest.mark.parametrize("restart_tier", [0, 1, 2], ids=["restart-I", "restart-II", "restart-III"])
@pytest.mark.parametrize("group", LANE)
async def test_restarting_any_tier_resets_every_tier_of_the_event(client, game, cat, monkeypatch, group, restart_tier):
    """Each event tower, a restart from each tier, with the other tiers fresh, mid-climb (a hero defeated, one
    damaged), cleared (chest claimed) and auto completed: every tier is back on floor 1 with fresh enemies and no
    hero state; completions, furthest floor, claimed chest, milestone points and unlocked exchange slots stay, AUTO
    COMPLETE stays lit on a tier cleared in this run, and first-time loot is not paid again."""
    pin_clocks(monkeypatch, tower_time(cat, group))
    player = game.player(client.public_id)
    (te,) = [t for t in ev.served(cat, ev._now()).tower_events if t.event_group_id == group]
    tower = await _definition(client, te.content_id)
    assert len(tower.maps) == 3, "the tiers this test restarts from"
    tids = [pb.TowerIdentifier(tower_id=te.content_id, map_id=m.id.map_id) for m in tower.maps]
    restart = tids[restart_tier]
    points_item = cat.milestones[te.milestone_reward_table_id].milestone_point_item_id
    energy = int(tower.maps[0].auto_complete_cost_id)
    grant_item(player, energy, 10_000)
    fresh = {t.map_id: _fresh_enemies(await _status(client, t)) for t in tids}
    assert all(all(e for _, e, _, _ in v) and v for v in fresh.values())
    reached: dict[int, int] = {t.map_id: 0 for t in tids}  # furthest floor before this run's last restart
    first_time_checked = 0

    async def win(i: int, hurt: bool = False) -> None:
        nonlocal first_time_checked
        st = await _status(client, tids[i])
        node = tower.maps[i].nodes[st.current_node]
        bs, got = await _win(client, game, tids[i], standard=False, hurt=hurt)
        heroes = [u for p in bs.players if p.is_human for sq in p.squads for u in sq.units]
        if st.current_node == 0:
            assert all(u.health_percent == 1.0 for u in heroes), "heroes start a restarted tier at full health"
        if st.current_node < reached[tids[i].map_id] and _first_time_only(node):
            assert not _first_time_only(node) & set(got), (i, st.current_node, "first-time loot paid again")
            first_time_checked += 1

    async def bring(i: int, state: str) -> None:
        m = tower.maps[i]
        if state == "mid-climb":
            await win(i)
            await win(i, hurt=True)
        elif state == "cleared":
            while (await _status(client, tids[i])).current_node < len(m.nodes):
                await win(i)
            if not (await _status(client, tids[i])).claimed_progression_loot:
                await client.call("claim_tower_progression_loot", pb.ClaimTowerProgressionLootRequest(id=tids[i]),
                                  pb.ClaimTowerProgressionLootResponse)
        elif state == "auto-completed":
            assert (await _status(client, tids[i])).auto_complete_enabled
            assert item_count(player, energy) >= event_cost(m)
            await client.call("tower_event_auto_win", pb.TowerEventAutoWinRequest(id=tids[i]),
                              pb.TowerEventAutoWinResponse)

    async def exchange_locked() -> set[int]:
        res = await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)
        sh = next(s for s in res.shipments if s.def_id == te.shipment_def_id)
        return {k for k, it in enumerate(sh.items) if it.is_locked}

    for state in ("fresh", "mid-climb", "cleared", "auto-completed"):
        for i in range(len(tids)):
            if i != restart_tier:
                await bring(i, state)
        # the tier restarted from: mid-climb, or itself cleared / auto completed
        await bring(restart_tier, state if state in ("cleared", "auto-completed") else "mid-climb")
        before = {t.map_id: await _status(client, t) for t in tids}
        assert before[restart.map_id].current_node > 0
        points, locked = item_count(player, points_item), await exchange_locked()

        await client.call("refresh_tower", pb.RefreshTowerRequest(id=restart), pb.RefreshTowerResponse)
        expired = {pb.ExpireRpcCacheMessage.FromString(d.payload).rpc_name
                   for d in client.last_envelope.dynamic_messages if d.type == pb.EXPIRE_RPC_CACHE_MESSAGE}
        assert "tower_status" in expired  # no cached tower_status answer of a tier outlives the restart

        # what the client reads back: the event screen's get_scheduled_events, then each tier's tower_status
        sched = await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
        carried = {s.id.map_id: s for s in sched.tower_event_statuses if s.id.tower_id == te.content_id}
        for t, m in zip(tids, tower.maps):
            old, st = before[t.map_id], await _status(client, t)
            assert carried[t.map_id] == st, (state, t.map_id)
            where = (state, f"restart {restart_tier}", f"tier {t.map_id}")
            assert (st.current_node, st.auto_win_used, st.refresh_timestamp) == (0, False, 0), where
            assert _fresh_enemies(st) == fresh[t.map_id], where
            for f in KEPT:
                assert getattr(st, f) == getattr(old, f), (where, f)
            assert st.auto_complete_enabled == (m.auto_complete_enabled and st.times_completed > 0), where
            if st.times_completed:
                assert st.auto_complete_enabled, where  # AUTO COMPLETE stays lit while re-climbing
            if st.claimed_progression_loot:
                again = await client.call_raw("claim_tower_progression_loot",
                                              pb.ClaimTowerProgressionLootRequest(id=t))
                assert again.response_code == pb.BAD_REQUEST, where
            reached[t.map_id] = int(st.highest_node_reached)
        assert item_count(player, points_item) == points and await exchange_locked() == locked, state
    assert first_time_checked, "no re-won floor had first-time-only loot to check"


async def test_restart_drops_a_tower_battle_in_flight_on_any_tier(client, game, cat, monkeypatch):
    """A battle started on tier II and not ended is gone after tier I's restart: its end cannot write the old
    battle's health onto tier II's fresh floor."""
    pin_clocks(monkeypatch, tower_time(cat, LANE[0]))
    (te,) = [t for t in ev.served(cat, ev._now()).tower_events if t.event_group_id == LANE[0]]
    grant_item(game.player(client.public_id), int(cat.tower_defs[te.content_id].maps[0].auto_complete_cost_id), 1000)
    one, two = (pb.TowerIdentifier(tower_id=te.content_id, map_id=m.id.map_id) for m in te.maps[:2])
    units = await tower_squad(client, game, te.content_id, two.map_id)
    await client.call("tower_event_battle_start", pb.TowerEventBattleStartRequest(id=two, units=units,
                      leader_unit=units[0]), pb.TowerEventBattleStartResponse)
    await client.call("refresh_tower", pb.RefreshTowerRequest(id=one), pb.RefreshTowerResponse)
    end = await client.call_raw("tower_event_battle_end", pb.TowerEventBattleEndRequest(win=True))
    assert end.response_code == pb.BAD_REQUEST
    assert (await _status(client, two)).current_node == 0


async def test_endurance_restart_resets_only_its_map_once_a_day(client, game, monkeypatch):
    """Towers of Endurance are unchanged: the map restarted alone, the others byte for byte as they were, another map
    can still be restarted the same day, and a refused second restart of the same map writes nothing."""
    t = pin_clocks(monkeypatch, ev._now())
    tower = await _definition(client, ev.STANDARD_TOWER_ID)
    tids = [pb.TowerIdentifier(tower_id=ev.STANDARD_TOWER_ID, map_id=m.id.map_id) for m in tower.maps[:3]]
    await _win(client, game, tids[0], standard=True)
    await _win(client, game, tids[0], standard=True, hurt=True)
    await _win(client, game, tids[1], standard=True)
    for _ in tower.maps[2].nodes:
        await _win(client, game, tids[2], standard=True)
    await client.call("refresh_tower", pb.RefreshTowerRequest(id=tids[2]), pb.RefreshTowerResponse)
    before = {x.map_id: (await _status(client, x)).SerializeToString() for x in tids}

    await client.call("refresh_tower", pb.RefreshTowerRequest(id=tids[0]), pb.RefreshTowerResponse)
    st = await _status(client, tids[0])
    assert (st.current_node, st.highest_node_reached, st.refresh_timestamp) == (0, 2, ev.day_end(t))
    assert all(s.is_enemy for s in st.unit_states)
    assert {x.map_id: (await _status(client, x)).SerializeToString() for x in tids[1:]} == {
        k: v for k, v in before.items() if k != tids[0].map_id}

    after_first = (await _status(client, tids[0])).SerializeToString()
    again = await client.call_raw("refresh_tower", pb.RefreshTowerRequest(id=tids[0]))
    assert again.response_code == pb.BAD_REQUEST
    assert (await _status(client, tids[0])).SerializeToString() == after_first
    await client.call("refresh_tower", pb.RefreshTowerRequest(id=tids[1]), pb.RefreshTowerResponse)
    assert (await _status(client, tids[1])).current_node == 0
