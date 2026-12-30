"""Server-played members on the expedition board (expeditions.advance / ai_target): they push toward the club's marked
rooms, else along the cheapest way to the floor's boss, leave the boss at AI_BOSS_FLOOR for the player, and what they
did shows on the board and the leaderboards."""

from __future__ import annotations

import copy
import dataclasses
from collections import deque

import pytest
from synthetic_archive import synthetic_archive  # noqa: F401  (fixture)
from test_expeditions import USER_ID, _battle, _club, _energy, _game, _put_state, _start, _state, member  # noqa: F401

from arcane_server.handlers import expeditions as ex
from arcane_server.inventory import item_count
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.usefixtures("synthetic_archive")

DAY = 86400


def _cost_to(st: dict, floor: int, done: set[tuple[int, int]], goal: ex.Room) -> int | None:
    """Rooms to complete to reach `goal` (0-1 BFS written apart from ex.route): battle / beacon / boss rooms cost one,
    empty and treasure rooms nothing, nothing past a boss."""
    cells = {(r.x, r.y): r for r in ex.floor_board(st, floor).rooms}
    dist = {c: 0 for c in done}
    q = deque(done)
    while q:
        c = q.popleft()
        if c not in done and cells[c].type == ex.BOSS:
            continue
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            n = (c[0] + dx, c[1] + dy)
            r = cells.get(n)
            if r is None or n in dist:
                continue
            free = r.type in (ex.EMPTY, ex.CHEST)
            dist[n] = dist[c] + (0 if free else 1)
            q.appendleft(n) if free else q.append(n)
    return dist.get((goal.x, goal.y))


def _complete(st: dict, floor: int, r: ex.Room) -> None:
    ex.room_state(st, floor, r.index)["done"] = True
    if r.type == ex.BOSS:
        ex.room_state(st, floor, r.index)["health"] = 0.0


def _boss(st: dict, floor: int) -> ex.Room:
    return next(r for r in ex.floor_board(st, floor).rooms if r.type == ex.BOSS)


@pytest.mark.parametrize("floor", [0, 1])  # the board and its mirror
async def test_a_marked_room_is_reached_along_a_cheapest_way(member, server, floor):  # noqa: F811
    """Every room of the board, marked alone: the members work only on rooms of a cheapest way to it and reach it in
    exactly as many completed rooms as that way costs."""
    game = _game(server)
    await _start(member, 0)
    base = _state(server)
    for f in range(floor):
        ex._clear_floor(base, f)
    for mark in ex.floor_board(base, floor).rooms:
        if mark.type in (ex.EMPTY, ex.CHEST):
            continue
        st = copy.deepcopy(base)
        st["marked"][str(floor)] = [[mark.x, mark.y]]
        need = _cost_to(st, floor, ex.completed(st, floor), mark)
        steps = 0
        while (mark.x, mark.y) not in ex.completed(st, floor):
            f, r = ex.ai_target(game, st, ex._now())
            assert f == floor and ex.visibility(r, ex.completed(st, floor)) == pb.UNLOCKED
            left = _cost_to(st, floor, ex.completed(st, floor), mark)
            _complete(st, floor, r)
            after = _cost_to(st, floor, ex.completed(st, floor), mark)
            assert (mark.x, mark.y) in ex.completed(st, floor) or after == left - 1, (mark, r)
            steps += 1
        assert steps == need, mark


async def test_the_nearest_mark_first_and_finished_marks_count_as_none(member, server):  # noqa: F811
    game = _game(server)
    await _start(member, 6)
    st = _state(server)
    done = ex.completed(st, 0)
    rooms = [r for r in ex.floor_board(st, 0).rooms if r.type == ex.BATTLE]
    near = min(rooms, key=lambda r: (_cost_to(st, 0, done, r), r.index))
    far = max(rooms, key=lambda r: (_cost_to(st, 0, done, r), -r.index))
    st["marked"]["0"] = [[far.x, far.y], [near.x, near.y]]
    assert ex.ai_target(game, st, ex._now()) == (0, near)
    # completed marks, and a boss already down to AI_BOSS_FLOOR, are no marks: the default way to the boss
    _complete(st, 0, near)
    _complete(st, 0, far)
    ex.room_state(st, 0, _boss(st, 0).index)["health"] = ex.AI_BOSS_FLOOR
    st["marked"]["0"] = [[near.x, near.y], [far.x, far.y], [_boss(st, 0).x, _boss(st, 0).y]]
    target = ex.ai_target(game, st, ex._now())
    assert target is not None and target[1].type == ex.DEPLOY  # boss left for the player: the beacons next


async def test_without_marks_the_members_push_to_the_boss_and_leave_it_to_the_player(member, server):  # noqa: F811
    """A whole season: the floor's boss is down to AI_BOSS_FLOOR, never killed by the members (no next floor, no floor
    chest); the player's battle finishes it and gets the chest. Every beacon chamber is out by then."""
    game = _game(server)
    await _start(member, 4)
    st = _state(server)
    assert ex.advance(game, _club(server), st, ex.season_end(game, st))
    boss = _boss(st, 0)
    assert ex._room_state_ro(st, 0, boss.index)["health"] == pytest.approx(ex.AI_BOSS_FLOOR)
    assert st["highest"] == 0 and not any(ps["pending"] for ps in st["players"].values())
    for r in ex.floor_board(st, 0).rooms:
        if r.type == ex.DEPLOY:
            assert ex._room_state_ro(st, 0, r.index).get("done")
    st["ai_at"] = ex.season_end(game, st)  # the members are done for this test
    _put_state(server, st)
    _energy(server)
    end = await _battle(member, server, 0, boss.x, boss.y, boss=True, win=True)
    assert end.room_completed and end.reward.id and _state(server)["highest"] == 1


async def test_catching_up_plays_the_same_as_stepping(member, server):  # noqa: F811
    game = _game(server)
    await _start(member, 2)
    a = _state(server)
    a["marked"]["0"] = [[r.x, r.y] for r in ex.floor_board(a, 0).rooms if r.type == ex.DEPLOY][:1]
    b = copy.deepcopy(a)
    start = a["started_at"]
    quiet = copy.deepcopy(a)  # nobody visits in the first AI_FIRST_VISIT_S[0]: the state still records how far it is played
    assert ex.advance(game, _club(server), quiet, start + ex.AI_FIRST_VISIT_S[0] - 1)
    assert quiet["ai_at"] == start + ex.AI_FIRST_VISIT_S[0] - 1 and not quiet["rooms"]
    for h in range(1, 3 * 24 + 1):
        ex.advance(game, _club(server), a, start + h * 3600)
    ex.advance(game, _club(server), b, start + 3 * DAY)
    assert a == b and a["rooms"]


async def test_members_results_show_on_the_board_and_the_leaderboards(member, server):  # noqa: F811
    game = _game(server)
    await _start(member, 4)
    st = _state(server)
    st["started_at"] -= 2 * DAY  # two days into the expedition
    _put_state(server, st)
    lb = await member.call("get_expedition_leaderboard", pb.GetExpeditionLeaderboardRequest(),
                           pb.GetExpeditionLeaderboardResponse)
    st = _state(server)
    ai = set(ex.clubs.server_played_members(game, _club(server)))
    assert {e.player.id for e in lb.leaderboard if e.current_score > 0} & ai
    assert sum(e.current_score for e in lb.leaderboard) == ex.club_xp(game, _club(server), st, ex._now())
    boss = _boss(st, 0)
    blb = await member.call("get_expedition_boss_leaderboard", pb.GetExpeditionBossLeaderboardRequest(
        floor=0, x=boss.x, y=boss.y), pb.GetExpeditionBossLeaderboardResponse)
    assert blb.leaderboard and {e.player.id for e in blb.leaderboard} <= ai
    won = next(r for r in ex.floor_board(st, 0).rooms if ex._room_state_ro(st, 0, r.index).get("by"))
    info = await member.call("get_room_info", pb.ExpeditionGetRoomInfoRequest(level=0, x=won.x, y=won.y),
                             pb.ExpeditionGetRoomInfoResponse)
    assert {b.completed_player.id for b in info.battle_room.battles if b.completed} & ai


async def test_no_server_played_members_no_progress(member, server):  # noqa: F811
    """Toggles.server_played_club_members off (multiplayer): only the humans move the board."""
    game = _game(server)
    game.settings = dataclasses.replace(game.settings, toggles=dataclasses.replace(
        game.settings.toggles, server_played_club_members=False))
    await _start(member, 4)
    st = _state(server)
    assert not ex.advance(game, _club(server), st, ex.season_end(game, st))
    assert not st["rooms"] and ex.club_xp(game, _club(server), st, ex._now()) == 0


def _a_member(game, club_id: str):
    pid = ex.clubs.server_played_members(game, club_id)[0]
    return pid, ex.clubs.member_player(game, pid)


async def test_ai_energy_keeps_the_tick_in_progress_and_the_start_count(member, server, monkeypatch):  # noqa: F811
    """Regeneration as for a player: a visit just before a tick does not throw the minutes counted so far away, and
    the start count stays whole even above a low level's regeneration cap."""
    game = _game(server)
    await _start(member, 0)
    st = _state(server)
    pid, player = _a_member(game, _club(server))
    ec = ex.energy.constants_for(game.gamedata, ex.energy_item(game))
    freq, amount = int(ec["generatedFrequencySeconds"]), int(ec["generatedAmount"])
    ps = ex.player_state(st, pid)
    t0 = st["started_at"]
    ps["ai_energy"] = [0, t0]
    have, at = ex._ai_energy(game, player, ps, st, t0 + freq - 60)  # a minute short of the first tick
    assert (have, at) == (0, t0)
    ps["ai_energy"] = [have, at]
    assert ex._ai_energy(game, player, ps, st, t0 + 2 * freq)[0] == 2 * amount
    monkeypatch.setattr(ex.energy, "regen_cap", lambda *a: 10)
    ps.pop("ai_energy")
    assert ex._ai_energy(game, player, ps, st, t0 + 5 * freq)[0] == int(ex._const(game, "expeditionStartEnergyCount", 24))


async def test_a_member_with_every_character_used_today_does_not_fight(member, server):  # noqa: F811
    game = _game(server)
    await _start(member, 0)
    st = _state(server)
    pid, player = _a_member(game, _club(server))
    t = st["started_at"] + 3600
    ps = ex.player_state(st, pid)
    ps["units_day"], ps["units"] = ex.day_start(t), [u.definition_id for u in player.unit_inventory]
    before = copy.deepcopy(st["rooms"])
    ex._ai_visit(game, _club(server), st, pid, t)
    assert st["rooms"] == before and ps["xp"] == 0 and ps["ai_energy"][0] == int(
        ex._const(game, "expeditionStartEnergyCount", 24))


async def test_the_members_scenario_replays_instead_of_piling_up(member, server):  # noqa: F811
    game = _game(server)
    player = game.player(USER_ID)
    first = ex.scenario_members_progress(game, _club(server), player, 4, 0, 6, ex._now())
    again = ex.scenario_members_progress(game, _club(server), player, 4, 0, 6, ex._now())
    assert first == again > 0


async def test_once_the_newest_floor_is_done_the_members_go_back_to_lower_floors(member, server):  # noqa: F811
    """Without marks the members finish the newest floor, then the rooms the lower floors still have open (newest
    floor first), so a club whose leader marks nothing still clears the whole board."""
    game = _game(server)
    await _start(member, 0)
    st = _state(server)
    ex._clear_floor(st, 1)  # floor 2 cleared, floor 1 untouched apart from its boss (the way down to floor 2)
    _complete(st, 0, _boss(st, 0))
    st["highest"] = 2
    for r in ex.floor_board(st, 2).rooms:  # the newest floor (3) has nothing left for them
        if r.type in (ex.BATTLE, ex.DEPLOY, ex.BOSS):
            _complete(st, 2, r)
    f, r = ex.ai_target(game, st, ex._now())
    assert f == 0 and r.type in (ex.BATTLE, ex.DEPLOY), (f, r)
    while (target := ex.ai_target(game, st, ex._now())) is not None:
        _complete(st, *target)
    assert all(ex.floor_progress(st, f) == 1.0 for f in range(3))


async def _boss_kill(member, server, floor: int) -> None:  # noqa: F811
    boss = _boss(_state(server), floor)
    end = await _battle(member, server, floor, boss.x, boss.y, boss=True, win=True)
    assert end.room_completed


def _at_tier_strength(monkeypatch, game, difficulty: int) -> None:
    """The club's server-played members as a club playing that tier: every playable character, at the tier's
    recommended level, stars and gear tier (the test population's members own a few dozen weaker ones)."""
    from arcane_server.game import playable_units
    from arcane_server.handlers import clubs
    from arcane_server.unit_stats import rules_for

    level, rarity, gear = ex.TIERS[difficulty]
    rules, plain, made = rules_for(game.gamedata), clubs.member_player, {}

    def strong(game_, pid):
        p = plain(game_, pid)
        if p is None or pid == USER_ID:
            return p
        if pid not in made:
            made[pid] = q = copy.deepcopy(p)
            owned = {u.definition_id for u in q.unit_inventory}
            q.unit_inventory.extend(rules.new_unit(int(d["id"])) for d in playable_units(game.gamedata)
                                    if int(d["id"]) not in owned)
            for u in q.unit_inventory:
                u.level, u.rarity, u.gear_tier = max(u.level, level), max(u.rarity, rarity), max(u.gear_tier, gear)
                u.gear_slot_equipped[:] = [True] * 6
                rules.refresh(u)
        return made[pid]

    monkeypatch.setattr(clubs, "member_player", strong)


async def test_a_club_without_marks_clears_the_top_tier_and_claims_every_milestone(member, server, monkeypatch):  # noqa: F811
    """A full season of the top tier with the server-played members (at the tier's strength) and no marks, the player
    landing each floor's final blow (as the members leave it): every room of every floor ends completed, the club
    total passes the last club milestone, and the player claims it through claim_event_milestone_reward."""
    from arcane_server.handlers import events

    game = _game(server)
    club, difficulty = _club(server), len(ex.TIERS) - 1
    _at_tier_strength(monkeypatch, game, difficulty)
    _, season_start, _ = ex.season_of(game, ex._now())
    t = season_start
    monkeypatch.setattr(ex, "_now", lambda: t)  # the RPCs see the loop's game time
    monkeypatch.setattr(events, "_now", lambda: t)
    await _start(member, difficulty)
    _energy(server, 1000)
    st = _state(server)
    end = ex.season_end(game, st)
    while t < end - 1 and any(ex.floor_progress(st, f) < 1.0 for f in range(ex.NUM_FLOORS)):
        t = min(end - 1, t + 1800)
        st = _state(server)
        ex.advance(game, club, st, t)
        _put_state(server, st)
        for f in range(ex.unlocked_floor(game, st, t) + 1):
            rs = ex._room_state_ro(st, f, _boss(st, f).index)
            if not rs.get("done") and float(rs.get("health", 1.0)) <= ex.AI_BOSS_FLOOR + 1e-9:
                await _boss_kill(member, server, f)
                st = _state(server)
    assert [ex.floor_progress(st, f) for f in range(ex.NUM_FLOORS)] == [1.0] * ex.NUM_FLOORS
    table = ex.club_milestones(game, st)
    total = ex.club_xp(game, club, st, t)
    assert total >= ex.full_clear_xp(game, st) >= table[-1][0], (total, table[-1][0])
    status = (await member.call("get_expedition_status", pb.ExpeditionStatusRequest(),
                                pb.ExpeditionStatusResponse)).status.milestone_reward_status
    assert status.club_points == total
    kida = item_count(game.player(USER_ID), ex.KIDA_TOKEN)
    res = await member.call("claim_event_milestone_reward", pb.ClaimEventMilestoneRewardRequest(
        reward_table_id=status.reward_table_id, reward_id=len(table) - 1, is_club_reward=True),
        pb.ClaimEventMilestoneRewardResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(ex.KIDA_TOKEN, table[-1][1][0][1])]
    assert item_count(game.player(USER_ID), ex.KIDA_TOKEN) == kida + table[-1][1][0][1]
