"""The expedition's floors (content expeditions/floor_maps.json): the rooms, how many battles each has, and which
characters its battles and beacon chambers take."""

from __future__ import annotations

import collections
import copy
import dataclasses

import pytest
from synthetic_archive import synthetic_archive  # noqa: F401
from test_expedition_ai import _at_tier_strength
from test_expeditions import (USER_ID, _battle, _club, _energy, _game, _put_state, _squad, _start,  # noqa: F401
                              _state, member)

from arcane_server import battle_restrictions
from arcane_server.handlers import expeditions as ex
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.usefixtures("synthetic_archive")
PLANS = [ex.Plan(season, small, d) for d in (0, 4, 5, 6, 7, 8) for season in range(max(map(len, ex.floor_maps(d))))
         for small in (False, True)]


def _reachable(board: ex.Floor) -> set[tuple[int, int]]:
    cells, seen, todo = {(r.x, r.y) for r in board.rooms}, {ex.ENTRANCE}, [ex.ENTRANCE]
    while todo:
        x, y = todo.pop()
        for c in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if c in cells and c not in seen:
                seen.add(c)
                todo.append(c)
    return seen


@pytest.mark.parametrize("plan", PLANS)
def test_every_floor_is_whole(plan):
    """One boss; a treasure chamber from floor 3 on, on the top two tiers from floor 2; no beacons up to tier 5, two on
    tier 6, four above it."""
    tier = plan.difficulty + 1
    for floor in range(ex.NUM_FLOORS):
        board = ex.plan_board(plan, floor)
        kinds = collections.Counter(r.type for r in board.rooms)
        assert (kinds[ex.BOSS], kinds[ex.CHEST]) == (1, int(floor >= (1 if tier >= 8 else 2)))
        assert kinds[ex.DEPLOY] == (0 if tier < 6 else 2 if tier == 6 else 4)
        assert board.at(*ex.ENTRANCE).type == ex.EMPTY
        assert _reachable(board) == {(r.x, r.y) for r in board.rooms}  # no room is cut off
        assert [r.index for r in board.rooms] == list(range(len(board.rooms)))
        assert not {(p.x, p.y) for p in board.props} & {(r.x, r.y) for r in board.rooms}
        battles = {r.battles for r in board.rooms if r.type == ex.BATTLE}
        assert battles == {3} if plan.small else battles <= {3, 5, 10} and len(battles) > 1
        assert all(r.battles == 0 for r in board.rooms if r.type != ex.BATTLE)
        beacons = [ex.beacon_of(board, r) for r in board.rooms if r.type == ex.DEPLOY]
        assert sorted(beacons) == sorted(b for b, _ in ex.BEACONS[:len(beacons)])  # one of each


def test_tiers_have_their_own_maps_and_seasons_take_turns():
    assert all(ex.floor_maps(d) is ex.floor_maps(3) for d in range(3))  # nobody mapped the lowest tiers
    boards = {str(m) for d in range(3, 9) for floor in ex.floor_maps(d) for m in floor}
    assert len(boards) == sum(len(floor) for d in range(3, 9) for floor in ex.floor_maps(d)) > 100
    n = len(ex.floor_maps(8)[0])
    rooms = [ex.plan_board(ex.Plan(season, False, 8), 0).rooms for season in range(n + 1)]
    assert len(set(rooms[:n])) == n and rooms[n] == rooms[0]


def test_a_map_can_note_which_beacon_a_chamber_lights():
    noted = next(b for s in range(7) for b in [ex.plan_board(ex.Plan(s, False, 7), 0)] if any(r.beacon for r in b.rooms))
    order = [ex.beacon_of(noted, r) for r in noted.rooms if r.type == ex.DEPLOY]
    assert order == [r.beacon for r in noted.rooms if r.type == ex.DEPLOY] and len(set(order)) == 4


def test_beacon_targets(server):
    """Tier 7 as the players noted them: 93,500, and 74,500 for Aladdin (a squad needs four, not five)."""
    game = _game(server)
    st = {"season": 0, "maps": True, "small": False, "difficulty": 6}
    room = lambda need: ex.Room(0, 0, 0, ex.DEPLOY, need=need)  # noqa: E731
    assert {n: ex.deploy_target(game, st, 0, room(n)) for n in ("KIN", "OCE", "PET", "INC", "DTH", "ALA")} == {
        "KIN": 93_500, "OCE": 93_500, "PET": 93_500, "INC": 93_500, "DTH": 93_500, "ALA": 74_500}
    assert ex.deploy_target(game, {**st, "small": True}, 0, room("KIN")) < 15_000


def test_tier_7_chests_are_the_players_notes():
    gold, club, passholder = ex.GOLD, ex.CLUB_COIN, ex.PASSHOLDER_COIN
    boss = [dict(ex.floor_rewards(6, f)) for f in range(5)]
    assert [(b[gold], b[club]) for b in boss] == [(12_500, 950), (15_000, 1050), (17_500, 1750), (20_000, 1250), (25_000, 1500)]
    assert [b.get(passholder, 0) for b in boss] == [0, 0, 0, 1000, 1000]
    assert [b.get(ex.GAMMA_RUNE, 0) for b in boss] == [0, 0, 0, 3, 5] and [b.get(ex.KIDA_TOKEN, 0) for b in boss] == [0, 0, 0, 1, 1]
    assert dict(ex.chest_rewards(6, 3)) == {gold: 15_000, club: 1000, passholder: 500, ex.BUCKET_TOKEN: 5, ex.DIE_TOKEN: 5,
                                            ex.MILO_TOKEN: 3}
    last = dict(ex.chest_rewards(6, 4))
    assert (last[gold], last[club], last[passholder], last[ex.GRAND_COIN], last[ex.ULTIMATE_TOKEN]) == (15_000, 1000, 1000, 5500, 100)


def _filters(gd, rule: int) -> list[tuple[int, set[str]]]:
    names = {int(c["id"]): c["nameKey"].removeprefix("UNIT_CATEGORY_") for c in gd.table("unitCategory")}
    r = gd.by_id("battleRestriction")[rule]
    return [(n, {names[int(c)] for c in f["categories"]}) for n, f in battle_restrictions.required_filters(r)]


def test_battle_rooms_take_the_tiers_rule_for_their_category(server):
    gd = _game(server).gamedata
    assert _filters(gd, ex.battle_rule(gd, 8, "ADV")) == [(5, {"ADVENTURER"})]
    assert _filters(gd, ex.battle_rule(gd, 8, "TAN")) == [(4, {"TANGLED"})]
    assert _filters(gd, ex.battle_rule(gd, 6, "KIN")) == [(5, {"KINGDOM"})]  # of 3 and 5: the most
    assert _filters(gd, ex.battle_rule(gd, 5, "KIN")) == [(3, {"KINGDOM"})]  # of 2, 3 and 5
    assert _filters(gd, ex.battle_rule(gd, 5, "OCE")) == [(5, {"OCEANIC"})]  # of 4 and 5
    assert _filters(gd, ex.battle_rule(gd, 8, "ONG")) == [(5, {"ONWARD", "GARGOYLES"})]
    assert _filters(gd, ex.battle_rule(gd, 5, "GAR")) == [(3, {"ONWARD", "GARGOYLES"})]  # tier 6 has no other
    assert ex.battle_rule(gd, 8, "ANY") == ex.battle_rule(gd, 6, "ANY") == 0 and ex.battle_rule(gd, 0, "ADV") == 0
    stars_only = gd.by_id("battleRestriction")[ex.battle_rule(gd, 5, "ANY")]
    assert not battle_restrictions.required_filters(stars_only)  # tier 6 asks stars and gear of everybody
    for d in range(len(ex.TIERS)):
        for need in ex.NEEDS:
            assert battle_restrictions.unsatisfiable(gd, ex.battle_rule(gd, d, need)) is None, (d, need)


def test_beacon_chambers_take_one_category(server):
    gd = _game(server).gamedata
    rules = gd.by_id("battleRestriction")
    names = {int(c["id"]): c["nameKey"].removeprefix("UNIT_CATEGORY_") for c in gd.table("unitCategory")}
    for need, want in ex.NEEDS.items():
        rule = ex.beacon_rule(gd, need)
        if want and any(r.type == ex.DEPLOY and r.need == need for p in PLANS for f in range(ex.NUM_FLOORS)
                        for r in ex.plan_board(p, f).rooms):
            assert {names[int(c)] for c in rules[rule]["unitFilter"]["categories"]} == set(want), need
    assert ex.beacon_rule(gd, "ANY") == 0


def _room(st, floor: int, **want) -> ex.Room:
    """An open room of the floor with these fields; everything before it is done."""
    board = ex.floor_board(st, floor)
    r = next(r for r in board.rooms if all(getattr(r, k) == v for k, v in want.items()))
    for o in board.rooms:
        if o.type in (ex.BATTLE, ex.DEPLOY) and o != r:
            ex.room_state(st, floor, o.index)["done"] = True
    return r


async def _info(member, r) -> pb.ExpeditionGetRoomInfoResponse:  # noqa: F811
    return await member.call("get_room_info", pb.ExpeditionGetRoomInfoRequest(level=0, x=r.x, y=r.y),
                             pb.ExpeditionGetRoomInfoResponse)


def _roster(game, categories: set[str], inside: bool) -> list[int]:
    """Five of the player's characters, made strong enough for any tier: in one of `categories`, or in none."""
    gd = game.gamedata
    ids = {int(c["id"]) for c in gd.table("unitCategory") if c["nameKey"].removeprefix("UNIT_CATEGORY_") in categories}
    from arcane_server.game import playable_units

    pick = [int(u["id"]) for u in playable_units(gd) if bool(ids & set(map(int, u.get("categories") or []))) is inside][:5]
    p = game.player(USER_ID)
    have = {u.definition_id: u for u in p.unit_inventory}
    for i in pick:
        u = have.get(i)
        if u is None:
            u = p.unit_inventory.add()
            u.CopyFrom(p.unit_inventory[0])
            u.definition_id = i
        u.level, u.rarity, u.gear_tier = 80, 7, 9
    game.save(USER_ID)
    return pick


async def test_a_ten_battle_room_with_a_rule(member, server):  # noqa: F811
    """Ten battles, all to be won; the client gets the rule, and a squad that breaks it is refused, as it greys out."""
    game = _game(server)
    await _start(member, 8)
    st = _state(server)
    r = _room(st, 0, need="ADV", battles=10)
    _put_state(server, st)
    rule = ex.battle_rule(game.gamedata, 8, "ADV")
    info = await _info(member, r)
    assert len(info.battle_room.battles) == 10 and info.battle_room.battle_restriction == rule
    _energy(server)
    wrong, right = _roster(game, {"ADVENTURER"}, False), _roster(game, {"ADVENTURER"}, True)
    env = await member.call_raw("club_expedition_battle_start", pb.ClubExpeditionBattleStartRequest(
        battle_index=0, room_x=r.x, room_y=r.y, floor_depth=0, units=wrong))
    assert env.response_code == pb.BAD_REQUEST
    for i in range(10):
        _energy(server)
        await member.call("club_expedition_battle_start", pb.ClubExpeditionBattleStartRequest(
            battle_index=i, room_x=r.x, room_y=r.y, floor_depth=0, units=right), pb.ClubExpeditionBattleStartResponse)
        end = await member.call("club_expedition_battle_end", pb.ClubExpeditionBattleEndRequest(win=True),
                                pb.ClubExpeditionBattleEndResponse)
        assert end.room_completed == (i == 9)
    env = await member.call_raw("club_expedition_battle_start", pb.ClubExpeditionBattleStartRequest(
        battle_index=10, room_x=r.x, room_y=r.y, floor_depth=0, units=right))
    assert env.response_code != pb.OK


async def test_a_beacon_chamber_takes_only_its_category(member, server):  # noqa: F811
    game = _game(server)
    await _start(member, 8)
    st = _state(server)
    r = _room(st, 0, type=ex.DEPLOY, need="PET")
    _put_state(server, st)
    info = await _info(member, r)
    assert info.deploy_room.requirement == ex.beacon_rule(game.gamedata, "PET") != 0
    env = await member.call_raw("deploy_units", pb.ExpeditionDeployUnitsRequest(
        units=_roster(game, {"PETER_PAN"}, False)[:1], x=r.x, y=r.y, floor=0))
    assert env.response_code == pb.BAD_REQUEST
    res = await member.call("deploy_units", pb.ExpeditionDeployUnitsRequest(
        units=_roster(game, {"PETER_PAN"}, True)[:1], x=r.x, y=r.y, floor=0), pb.ExpeditionDeployUnitsResponse)
    assert res.num_deployed_units == 1
    prog = await member.call("get_expedition_progress", pb.ExpeditionProgressRequest(), pb.ExpeditionProgressResponse)
    needs = {(x.room_type, x.requirement) for x in prog.floors[0].rooms}
    assert (pb.DEPLOY, info.deploy_room.requirement) in needs
    assert (pb.BATTLE, ex.battle_rule(game.gamedata, 8, "ADV")) in needs and (pb.BATTLE, 0) in needs


async def test_a_chambers_places_are_per_member_and_day(member, server, monkeypatch):  # noqa: F811
    """Ten characters a day too weak for the target do not close the chamber for good: the next day it takes more."""
    game = _game(server)
    now = [ex._now()]
    monkeypatch.setattr(ex, "_now", lambda: now[0])
    monkeypatch.setattr(ex, "DEPLOY_MAX_UNITS", 1)
    game.settings = dataclasses.replace(game.settings, toggles=dataclasses.replace(
        game.settings.toggles, server_played_club_members=False))
    await _start(member, 8)
    st = _state(server)
    r = _room(st, 0, type=ex.DEPLOY, need="PET")
    _put_state(server, st)
    units = _roster(game, {"PETER_PAN"}, True)

    async def place(unit: int) -> int:
        return (await member.call_raw("deploy_units", pb.ExpeditionDeployUnitsRequest(
            units=[unit], x=r.x, y=r.y, floor=0))).response_code

    assert await place(units[0]) == pb.OK and await place(units[1]) == pb.BAD_REQUEST
    assert (await _info(member, r)).deploy_room.num_previously_deployed_units == 1
    now[0] += 86400
    assert (await _info(member, r)).deploy_room.num_previously_deployed_units == 0
    assert await place(units[1]) == pb.OK


async def test_an_expedition_under_way_keeps_its_board(member, server):  # noqa: F811
    """Started before the floors had maps: the same 41 rooms, three battles each, nothing required; the next one the
    club starts has the maps."""
    game = _game(server)
    await _start(member, 8)
    st = _state(server)
    assert len(ex.floor_board(st, 0).rooms) != 41
    st.pop("maps")
    _put_state(server, st)
    lay = (await member.call("get_floor_layout", pb.ExpeditionFloorLayoutRequest(level=0),
                             pb.ExpeditionFloorLayoutResponse)).layout
    assert len(lay.rooms) == 41
    r = ex.floor_board(st, 0).at(1, 0)
    info = await _info(member, r)
    assert len(info.battle_room.battles) == 3 and not info.battle_room.battle_restriction
    assert ex.club_milestones(game, st)[-1][0] <= ex.full_clear_xp(game, st) < 45_000


async def test_a_handful_of_members_get_three_battles_a_room(member, server):  # noqa: F811
    """A club of a few people cannot win ten battles in every room (3 a day each): its rooms have three."""
    game = _game(server)
    game.settings = dataclasses.replace(game.settings, toggles=dataclasses.replace(
        game.settings.toggles, server_played_club_members=False))
    await _start(member, 0)
    assert {r.battles for r in ex.floor_board(_state(server), 0).rooms if r.type == ex.BATTLE} == {3}


async def test_members_bring_the_characters_a_room_asks_for(member, server, monkeypatch):  # noqa: F811
    game = _game(server)
    gd = game.gamedata
    await _start(member, 4)
    st = _state(server)
    fought = []
    real = ex._ai_battle

    def spy(game, st, floor, r, pid, ps, squad, *a):
        fought.append((r.need, battle_restrictions.restriction_problem(gd, ex.battle_rule(gd, 4, r.need), squad)))
        return real(game, st, floor, r, pid, ps, squad, *a)

    monkeypatch.setattr(ex, "_ai_battle", spy)
    ex.advance(game, _club(server), st, st["started_at"] + 3 * 86400)
    assert fought and {p for _, p in fought} == {None} and len({n for n, _ in fought}) >= 3


@pytest.mark.parametrize("season", [0, 1])
@pytest.mark.parametrize("difficulty", [0, 4, 8])
async def test_a_full_club_can_finish_the_board(member, server, monkeypatch, difficulty, season):  # noqa: F811
    """A full club at the tier's strength, with the player only finishing each boss, clear every floor and reach every
    milestone within the expedition."""
    game = _game(server)
    _at_tier_strength(monkeypatch, game, difficulty)
    await _start(member, difficulty)
    st = _state(server)
    st["season"] += (st["season"] + season) % 2
    st["started_at"] = ex.season_end(game, st) - ex.season_length(game)
    st.pop("ai_at", None)
    end = ex.season_end(game, st)
    for day in range(1, ex.season_length(game) // 86400 + 1):
        ex.advance(game, _club(server), st, min(end, st["started_at"] + day * 86400))
        f = int(st["highest"])
        boss = next(r for r in ex.floor_board(st, f).rooms if r.type == ex.BOSS)
        rs = ex.room_state(st, f, boss.index)
        if float(rs.get("health", 1.0)) <= ex.AI_BOSS_FLOOR + 1e-6:
            rs["done"], rs["health"] = True, 0.0
            st["highest"] = min(f + 1, ex.NUM_FLOORS - 1)
    progress = [round(ex.floor_progress(st, f), 2) for f in range(ex.NUM_FLOORS)]
    xp = ex.club_xp(game, _club(server), st, end)
    needs = [n for n, _, _ in ex.club_milestones(game, st)]
    assert st["highest"] == ex.NUM_FLOORS - 1 and xp >= needs[-1], (progress, xp, needs)


def test_milestones_step_by_five_thousand_where_the_board_allows(server):
    """Tiers 4 and below have few battles and no beacons: there the later ones are closer, within the full clear."""
    game = _game(server)
    for plan in PLANS:
        st = {"difficulty": plan.difficulty, "season": plan.season, "maps": True, "small": plan.small}
        needs = [n for n, _, _ in ex.club_milestones(game, st)]
        assert needs[:3] == [5000, 10_000, 15_000] and all(a < b for a, b in zip(needs, needs[1:]))
        assert needs[-1] <= ex.full_clear_xp(game, st)
        if not plan.small and plan.difficulty >= 4:
            assert needs == [5000 * i for i in range(1, len(needs) + 1)]


def test_blocked_rooms_are_blocked_on_their_own_floor_only(server):
    game = _game(server)
    st = ex._fresh(0)
    st.update(started=True, started_at=0, highest=1)
    ex._clear_floor(st, 0)
    way = ex.ai_target(game, copy.deepcopy(st), ex._now())
    assert way is not None and way[0] == 1
    assert ex.ai_target(game, st, ex._now(), frozenset({(0, way[1].index)})) == way
    assert ex.ai_target(game, st, ex._now(), frozenset({(1, way[1].index)})) != way
