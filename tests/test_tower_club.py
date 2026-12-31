"""Club milestones of the tower events (handlers/tower_club.py): every tower's club table as the original had it, the
club total (the human members' Event Tower XP as earned + the server-played members' run), claims through the
milestone RPCs, the end-of-run automatic grant, the mid-run joiner rule and the multiplayer profile. Every test runs
at a fixed instant (FIXED_START), never at the real date."""

from __future__ import annotations

import dataclasses
import uuid

import pytest
from conftest import GameClient, tower_squad
from synthetic_archive import HOME_CLUB, synthetic_archive  # noqa: F401  (fixture)
from synthetic_archive import USER_ID as HOME_MEMBER
from test_events import first_time, pin_clocks

from arcane_server import content_data
from arcane_server.handlers import clubs, tower_club
from arcane_server.handlers import events as ev
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.usefixtures("synthetic_archive")

FIXED_START = 1_767_571_200  # 2026-01-05 00:00 UTC, a Monday: the first runs are searched from here
CLUB = HOME_CLUB  # the test population's full home club
USER_ID = HOME_MEMBER  # one of its members
TOWER_ENERGY = 6821013986026800
TOWERS = content_data.TOWERS  # stitch, rapunzel, gargoyles, hunchback, triton
# the club milestones' rewards besides the tower's own character token: gold, level up potions, Ultimate Chest tokens,
# club coins, gems, Beta and Gamma ability runes
CLUB_ITEMS = {13, 26, 6463010382463932, 3058145459290044, 31, 3883066061505188, 6221535176831871}


@dataclasses.dataclass(frozen=True)
class Run:
    tower: pb.TowerEvent  # as served in the run (its window)
    table: int

    @property
    def begin(self) -> int:
        return self.tower.begin_timestamp

    @property
    def end(self) -> int:
        return self.tower.end_timestamp

    @property
    def mid(self) -> int:
        return (self.begin + self.end) // 2


def _game(server):
    from arcane_server.app import GAME

    return server.app[GAME]


def _tower_id(name: str) -> int:
    return content_data.parse(content_data.doc(f"towers/{name}.json")["tower_event"], pb.TowerEvent).content_id


def _run(cat: ev.Catalog, name: str) -> Run:
    tid = _tower_id(name)
    group = cat.tower_events[tid].event_group_id
    at = first_time(cat, lambda ws: any(w.lane == "tower" and w.group_id == group for w in ws), start=FIXED_START)
    t = ev.active_tower_event(cat, tid, at)
    return Run(t, t.milestone_reward_table_id)


@pytest.fixture(params=TOWERS)
def name(request):
    return request.param


@pytest.fixture
async def member(server):
    anon = "test-" + uuid.uuid4().hex
    _game(server).db.create_account(anon, public_id=USER_ID)
    c = GameClient(server, anon)
    await c.login()
    yield c
    await c.ws.close()


@pytest.fixture
def run(server, name, member):
    """The tower's first run from FIXED_START. The memberships are as stored (the test population's join times, years
    before it): every member counts."""
    game = _game(server)
    r = _run(ev.catalog(game), name)
    assert clubs.membership(game, USER_ID).club_id == CLUB
    assert all(m.joined_at <= r.begin for m in clubs.club_members(game, CLUB))
    return r


def _shipped_table(name: str) -> list[tuple[int, list[tuple[int, int]]]]:
    """(threshold, [(item, count)]) per club milestone as the tower's content ships it: Rapunzel's milestone table,
    the other towers' "club_milestones"."""
    tdoc = content_data.doc(f"towers/{name}.json")
    if name == "rapunzel":
        table = content_data.parse(tdoc["milestone_table"]["table"], pb.EventMilestoneRewardTable)
        return [(r.required_value, [(i.item_id, i.count_min) for i in r.items]) for r in table.club_rewards]
    return [(ms["points"], [(int(i["id"]), int(i["count"])) for i in ms["rewards"]]) for ms in tdoc["club_milestones"]]


def _token(name: str) -> int:
    """The tower's character token (the personal milestone with a character's art)."""
    tdoc = content_data.doc(f"towers/{name}.json")
    if name == "rapunzel":
        table = content_data.parse(tdoc["milestone_table"]["table"], pb.EventMilestoneRewardTable)
        return next(r.items[0].item_id for r in table.personal_rewards if r.background_image.startswith("store_char_2x_"))
    return next(int(m["rewards"][0]["id"]) for m in tdoc["milestones"] if m["background_image"].startswith("store_char_2x_"))


async def _table(client, r: Run) -> pb.GetEventMilestoneRewardsResponse:
    return await client.call("get_event_milestone_rewards", pb.GetEventMilestoneRewardsRequest(
        reward_table_id=r.table), pb.GetEventMilestoneRewardsResponse)


async def _status(client, r: Run) -> pb.EventMilestoneRewardStatus:
    sched = await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    return next(s for s in sched.milestone_reward_statuses if s.reward_table_id == r.table)


async def _claim(client, r: Run, reward_id: int):
    return await client.call_raw("claim_event_milestone_reward", pb.ClaimEventMilestoneRewardRequest(
        reward_table_id=r.table, reward_id=reward_id, is_club_reward=True))


def _ai_total(game, r: Run, at: int | None) -> int:
    return sum(tower_club.ai_points(CLUB, pid, r.tower, at) for pid in clubs.server_played_members(game, CLUB))


async def test_club_table_is_the_originals(server, member, run, name, monkeypatch):
    """Every tower: the CLUB tab lists the 20 club milestones its content ships, each with its art. Stitch and King
    Triton ask for Rapunzel's thresholds (24,600 to 1,414,500), Gargoyles and Hunchback for 24,730 to 1,421,980; every
    reward is one of the club reward items or the tower's own character token."""
    pin_clocks(monkeypatch, run.mid)
    res = await _table(member, run)
    got = [(r.required_value, [(i.item_id, i.count_min) for i in r.items]) for r in res.reward_table.club_rewards]
    assert got == _shipped_table(name) and len(got) == 20
    assert [r.id for r in res.reward_table.club_rewards] == list(range(20))
    assert all(r.background_image and all(i.guaranteed and i.count_min == i.count_max for i in r.items)
               for r in res.reward_table.club_rewards)
    needs = [n for n, _ in got]
    if name in ("stitch", "triton"):
        assert needs == [n for n, _ in _shipped_table("rapunzel")]
    elif name in ("gargoyles", "hunchback"):
        assert (needs[0], needs[-1]) == (24_730, 1_421_980)
    assert {i for _, items in got for i, _ in items} <= CLUB_ITEMS | {_token(name)}


async def test_fresh_run_shows_the_club_and_every_member_at_zero(server, member, run, monkeypatch):
    """At the run's start: the player's club stamped, no club XP yet, every member listed (all 50, zeros included)."""
    game = _game(server)
    pin_clocks(monkeypatch, run.begin)
    st = await _status(member, run)
    assert (st.stamped_public_club_id, st.club_points) == (CLUB, 0)
    assert len(st.club_rewards) == 20 and not any(r.claimed for r in st.club_rewards)
    res = await _table(member, run)
    assert res.stamped_public_club_id == CLUB
    assert len(res.club_members) == len(clubs.club_members(game, CLUB)) == clubs.MAX_ROSTER
    assert all(m.amount_earned == 0 for m in res.club_members)
    assert (await _claim(member, run, 0)).response_code == pb.BAD_REQUEST  # nothing reached yet


async def test_mid_run_total_and_club_claims(server, member, run, monkeypatch):
    """Mid-run: the club total is the player's Event Tower XP as earned (a tower battle, an instant battle, an auto
    complete: every way it is granted) plus the server-played members' share of their run so far; the status and the
    member list agree; a reached club milestone is claimed through claim_event_milestone_reward {is_club_reward} once,
    an unreached one is refused."""
    game = _game(server)
    pin_clocks(monkeypatch, run.mid)
    player = game.player(member.public_id)
    point = ev.catalog(game).milestones[run.table].milestone_point_item_id
    grant_item(player, TOWER_ENERGY, 500)
    tid = pb.TowerIdentifier(tower_id=run.tower.content_id, map_id=0)
    m = ev.catalog(game).tower_defs[run.tower.content_id].maps[0]
    for _ in m.nodes:  # clear tier I: tower_event_battle_end
        units = await tower_squad(member, game, run.tower.content_id)
        start = await member.call("tower_event_battle_start", pb.TowerEventBattleStartRequest(
            id=tid, units=units, leader_unit=units[0]), pb.TowerEventBattleStartResponse)
        bs = pb.BattleLib_Bootstrap.FromString(start.bootstrap_bytes)
        await member.call("tower_event_battle_end", pb.TowerEventBattleEndRequest(win=True, units=[
            pb.UnitBattleResult(persistent_id=u.persistent_id, is_alive=p.is_human, health_percent=1.0 * p.is_human)
            for p in bs.players for u in p.squads[0].units]), pb.TowerEventBattleEndResponse)
    await member.call("instant_battle_tower_event", pb.InstantBattleTowerEventRequest(
        tower_id=tid, node_id=len(m.nodes) - 1, num_battles=2), pb.InstantBattleTowerEventResponse)
    await member.call("tower_event_auto_win", pb.TowerEventAutoWinRequest(id=tid), pb.TowerEventAutoWinResponse)
    mine = item_count(player, point)
    assert mine > 0
    ai = _ai_total(game, run, run.mid)
    assert 0 < ai < _ai_total(game, run, None)
    st = await _status(member, run)
    assert st.club_points == mine + ai
    res = await _table(member, run)
    rows = {r.player.id: r.amount_earned for r in res.club_members}
    assert rows[USER_ID] == mine and sum(rows.values()) == st.club_points
    assert [r.amount_earned for r in res.club_members] == sorted(rows.values(), reverse=True)
    reached = [r for r in res.reward_table.club_rewards if r.required_value <= st.club_points]
    assert reached, st.club_points
    before = item_count(player, reached[0].items[0].item_id)
    ok = await member.call("claim_event_milestone_reward", pb.ClaimEventMilestoneRewardRequest(
        reward_table_id=run.table, reward_id=reached[0].id, is_club_reward=True), pb.ClaimEventMilestoneRewardResponse)
    got = {i.id: i.count for i in ok.inventory_delta.items}
    assert got == {i.item_id: i.count_min for i in reached[0].items}
    assert item_count(player, reached[0].items[0].item_id) == before + reached[0].items[0].count_min
    assert (await _claim(member, run, reached[0].id)).response_code == pb.BAD_REQUEST  # once
    unreached = next(r for r in res.reward_table.club_rewards if r.required_value > st.club_points)
    assert (await _claim(member, run, unreached.id)).response_code == pb.BAD_REQUEST
    st = await _status(member, run)
    assert [r.id for r in st.club_rewards if r.claimed] == [reached[0].id]
    # the milestone page, opened again, shows the same reward collected (its CLAIM button must not come back)
    page = (await _table(member, run)).reward_table
    assert [r.id for r in page.club_rewards if r.claimed] == [reached[0].id]
    assert item_count(player, point) == mine  # a club claim spends no personal XP


async def test_the_run_end_grants_the_unclaimed_club_milestones(server, member, run, monkeypatch):
    """After the run: the club milestones the club reached by its end (the members' whole run) that the player did
    not claim are granted with the personal ones on the next get_scheduled_events, once."""
    game = _game(server)
    pin_clocks(monkeypatch, run.mid)
    await _status(member, run)  # the player saw the run
    assert (await _claim(member, run, 0)).response_code == pb.OK  # 24,600-ish: a half run of 49 members
    final = _ai_total(game, run, None)
    table = ev.catalog(game).milestones[run.table]
    due = [r for r in table.club_rewards if r.id != 0 and r.required_value <= final]
    assert len(due) >= tower_club.MUST_REACH - 1
    pin_clocks(monkeypatch, run.end + 3600)
    sched = await member.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    assert list(sched.expired_milestone_rewards.table_ids) == [run.table]
    got: dict[int, int] = {}
    for i in sched.resolved_milestone_rewards.items:
        got[i.id] = got.get(i.id, 0) + i.count
    want: dict[int, int] = {}
    for r in due:
        for i in r.items:
            want[i.item_id] = want.get(i.item_id, 0) + i.count_min
    assert got == want
    again = await member.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    assert not again.expired_milestone_rewards.table_ids


async def test_a_member_who_joined_during_the_run_does_not_count(server, member, run, monkeypatch):
    """The original's rule: only the club the player was in when the event began. Joined mid-run: no stamped club,
    nothing to claim, its XP not in the club total; a server-played member who joined mid-run earns nothing for it."""
    game = _game(server)
    pin_clocks(monkeypatch, run.mid)
    me = clubs.membership(game, USER_ID)
    clubs._set_member(game, dataclasses.replace(me, joined_at=run.begin + 3600))
    ai = clubs.server_played_members(game, CLUB)
    late = clubs.membership(game, ai[0])
    clubs._set_member(game, dataclasses.replace(late, joined_at=run.begin + 3600))
    tower_club.credit(game, USER_ID, run.tower, 5000)
    st = await _status(member, run)
    assert st.stamped_public_club_id == "" and st.club_points == 0
    assert (await _claim(member, run, 0)).response_code == pb.BAD_REQUEST
    points = tower_club.member_points(game, CLUB, run.tower, run.mid)
    assert USER_ID not in points and ai[0] not in points and len(points) == len(ai) - 1
    rows = {r.player.id: r.amount_earned for r in (await _table(member, run)).club_members}
    assert rows[USER_ID] == 0 and rows[ai[0]] == 0  # listed (in the roster), counted for nothing


async def test_multiplayer_counts_the_real_members(server, member, run, monkeypatch):
    """Multiplayer (no server-played members): the club total is what its human members earned, each credited as
    they earn it; a member who leaves mid-run keeps its XP in the club's total but can no longer claim."""
    game = _game(server)
    monkeypatch.setattr(game, "settings", dataclasses.replace(game.settings, toggles=dataclasses.replace(
        game.settings.toggles, server_played_club_members=False)))
    pin_clocks(monkeypatch, run.mid)
    other = next(m.public_id for m in clubs.club_members(game, CLUB) if m.public_id != USER_ID)
    tower_club.credit(game, other, run.tower, 30_000)
    tower_club.credit(game, USER_ID, run.tower, 2_000)
    st = await _status(member, run)
    assert (st.stamped_public_club_id, st.club_points) == (CLUB, 32_000)
    rows = {r.player.id: r.amount_earned for r in (await _table(member, run)).club_members}
    assert rows[other] == 30_000 and rows[USER_ID] == 2_000 and sum(rows.values()) == 32_000
    assert (await _claim(member, run, 0)).response_code == pb.OK  # 24,600 / 24,730
    clubs._conn(game).execute("DELETE FROM club_member WHERE public_id=?", (other,))  # it leaves
    assert (await _status(member, run)).club_points == 32_000
    assert tower_club.stamped_club(game, other, run.begin) == ""


def test_server_played_members_are_deterministic_and_within_a_run(server):
    """A member's run total is a seeded draw in AI_RUN_RANGE (same club, member, tower and run: same total), earned in
    proportion to the elapsed run, in tens, all of it by the end; independent of how often it is looked at."""
    game = _game(server)
    cat = ev.catalog(game)
    r = _run(cat, "rapunzel")
    lo, hi = tower_club.AI_RUN_RANGE
    pid = clubs.server_played_members(game, CLUB)[0]
    total = tower_club.ai_run_total(CLUB, pid, r.tower.content_id, ev.run_key(r.begin))
    assert lo <= total <= hi and total % tower_club.XP_STEP == 0
    assert total == tower_club.ai_run_total(CLUB, pid, r.tower.content_id, ev.run_key(r.begin))
    seen = [tower_club.ai_points(CLUB, pid, r.tower, t) for t in range(r.begin, r.end + 1, 3600)]
    assert seen[0] == 0 and seen == sorted(seen) and all(v % tower_club.XP_STEP == 0 for v in seen)
    assert tower_club.ai_points(CLUB, pid, r.tower, r.end) == tower_club.ai_points(CLUB, pid, r.tower, None) == total
    draws = [tower_club.ai_run_total(CLUB, f"p{i}", 1, 0) for i in range(3000)]
    mean, var = tower_club.ai_run_stats()
    assert min(draws) >= lo and max(draws) <= hi
    assert abs(sum(draws) / len(draws) - mean) < 4 * (var / len(draws)) ** 0.5


@pytest.mark.parametrize("tower", TOWERS)
def test_a_full_club_reaches_half_the_milestones_and_the_report_names_the_rest(server, tower):
    """Every tower: 49 server-played members' low run (expected less two sd, the player's own XP not counted) reaches
    at least MUST_REACH club milestones; the top ones (about 1.4 million: 28,000 from each of 50 members, near a
    player's personal top) are out of reach at a realistic rate and the report says so with numbers; a member's most
    is within what one run's free energy earns."""
    game = _game(server)
    (r,) = [x for x in tower_club.reach(game) if x.tower_id == _tower_id(tower)]
    assert tower_club.MUST_REACH <= r.reached < len(r.thresholds) == 20
    assert r.thresholds[-1] > r.expected and tower_club.AI_RUN_RANGE[1] <= r.free_run_xp
    assert r.expected == tower_club.FULL_ROSTER * sum(tower_club.AI_RUN_RANGE) // 2
    line = next(x for x in tower_club.reach_report(game) if x.startswith(f"tower {r.tower_id}:"))
    assert f"{r.reached} of 20" in line and f"top {r.thresholds[-1]}" in line
    assert tower_club.content_problems(game) == []


def test_item_sources_list_the_club_rewards(server):
    """FIND (item_sources.tower_events_source) lists every tower's club rewards, tagged as club milestones."""
    from arcane_server import item_sources

    game = _game(server)
    cat = ev.catalog(game)
    r = _run(cat, "gargoyles")
    grants = [g for g in item_sources.tower_events_source(game, r.begin, r.end) if g.gate == "club milestone"]
    table = cat.milestones[r.table]
    assert {i.item_id for c in table.club_rewards for i in c.items} == {g.item for g in grants}
