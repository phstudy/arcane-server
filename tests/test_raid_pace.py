"""The server-played members' raid pace (raids.members_progress): an active full club's members bring every tier down
to the floor within its time, neither in minutes nor too slowly for the top club milestone of the shortest season
(raids.pace_problems, a startup check), and the pace rests on battles measured on the device."""

from __future__ import annotations

import copy
import statistics

import pytest
from test_raid_xp import OFFICIAL_BATTLE_ENDS
from test_raids import CLUB_ID, CLUB_SIZE, _game, _gd, member  # noqa: F401  (fixture)

from arcane_server.handlers import clubs, raid_milestones, raids
from arcane_server.proto import serverproto_pb2 as pb

pytestmark = pytest.mark.requires_client_data

CLUB = CLUB_ID
CASES = [(rid, tier) for rid, info in raids.RAIDS.items() for tier in range(info.tiers)]
IDS = [f"{raids.RAIDS[r].key}-{t + 1}" for r, t in CASES]
HOUR = 3600


@pytest.fixture
def full_club(member, server):  # noqa: F811
    """CLUB_ID filled up to a full club (raids.FULL_CLUB): the test player and 49 server-played members, so the bosses
    have their full health (raids.health_scale)."""
    from arcane_server import game as g

    game = _game(server)
    for i in range(CLUB_SIZE, raids.FULL_CLUB):
        pid = f"0000A{i:03d}"
        p = g.new_player(game.gamedata, pid, 1_600_000_000)
        p.username, p.level = f"Player{i}", 70
        game.db.save_player(p)
        clubs._set_member(game, clubs.Member(pid, CLUB, pb.MEMBER_ROLE, 1_600_000_000 + i, 0))
    assert raids.health_scale(game, CLUB) == 1.0
    return member


@pytest.mark.parametrize(("raid_id", "tier"), CASES, ids=IDS)
async def test_members_bring_every_tier_to_the_floor_through_the_raid_tick(member, server, raid_id, tier):  # noqa: F811
    """Every raid and tier, through the raid's own tick: the members take the bosses to AI_HEALTH_FLOOR exactly when
    members_clear_s says, within the tier's time (the heroic's two days included), never in minutes, leaving the player
    a share to hit first and the final blow."""
    game, info = _game(server), raids.RAIDS[raid_id]
    now = raids.now_s()
    raids.start_in_progress(game, CLUB, info, tier, now, 1.0, 0)
    st = raids.load_state(game, CLUB, info.id)
    clear = raids.members_clear_s(info, tier, st["attempt_id"])
    assert clear is not None and clear < info.spec(tier).duration_days * 86400
    assert clear > (10 if info.spec(tier).heroic else 24) * HOUR
    assert raids.members_progress(info, tier, st["attempt_id"], HOUR) < 0.25
    raids._tick(game, CLUB, info, st, now + int(clear) - 1)
    assert raids.overall_health(st) > raids.AI_HEALTH_FLOOR + 1e-6
    raids._tick(game, CLUB, info, st, now + int(clear) + 1)
    assert raids.overall_health(st) == pytest.approx(raids.AI_HEALTH_FLOOR, abs=5e-4)  # Lythos: its body follows
    assert st["state"] == raids.pb.IN_PROGRESS  # the final blow is the player's


@pytest.mark.parametrize(("raid_id", "tier"), CASES, ids=IDS)
async def test_members_never_pass_the_floor_before_their_clear(member, server, raid_id, tier):  # noqa: F811
    """Every raid and tier, 40 fixed attempts (each its own session order): a second before members_clear_s the bosses
    still stand above AI_HEALTH_FLOOR, also where a boss is only the model of the others (the Titans' Lythos body,
    whose health follows its heads): the members' damage takes off exactly their share of the overall health."""
    game, info = _game(server), raids.RAIDS[raid_id]
    now = raids.now_s()
    raids.start_in_progress(game, CLUB, info, tier, now, 1.0, 0)
    start = raids.load_state(game, CLUB, info.id)
    for k in range(40):
        st = copy.deepcopy(start)
        st["attempt_id"] = f"floor:{k}"
        clear = raids.members_clear_s(info, tier, st["attempt_id"])
        raids._tick(game, CLUB, info, st, now + int(clear) - 1)
        taken = raids.members_progress(info, tier, st["attempt_id"], int(clear) - 1)
        assert raids.overall_health(st) == pytest.approx(1.0 - taken, abs=1e-6), k
        assert raids.overall_health(st) > raids.AI_HEALTH_FLOOR + 1e-6, k


@pytest.mark.parametrize("raid_id", list(raids.RAIDS), ids=[i.key for i in raids.RAIDS.values()])
async def test_a_season_of_heroics_reaches_the_top_milestone(full_club, server, monkeypatch, raid_id):
    """A season of SEASON_DAYS played through the raid's own tick in a full club: the player starts the heroic as soon
    as its cooldown ends and lands the final blow as soon as the members reach the floor; the club's raid XP (members'
    and player's) reaches the raid's top milestone."""
    game, info = _game(server), raids.RAIDS[raid_id]
    heroic = info.tiers - 1
    credited = []
    monkeypatch.setattr(raid_milestones, "credit", lambda g, c, p, i, xp, now: credited.append(xp))
    t = raids.now_s()
    season_end = t + raids.SEASON_DAYS * 86400
    clears = 0
    while t < season_end:
        raids.start_in_progress(game, CLUB, info, heroic, t, 1.0, 0)
        st = raids.load_state(game, CLUB, info.id)
        while st["state"] == raids.pb.IN_PROGRESS and raids.overall_health(st) > raids.AI_HEALTH_FLOOR + 1e-6:
            t += HOUR
            raids._tick(game, CLUB, info, st, t)
        if t > season_end or st["state"] != raids.pb.IN_PROGRESS:
            break
        left = raids.overall_health(st) * raids.full_clear_health(game.gamedata, info, heroic)
        credited.append(info.xp_earned(heroic, int(left)))  # the player's final blow
        for e in st["enemies"]:
            e["hp"] = 0.0
        raids._tick(game, CLUB, info, st, t)
        assert st["state"] == raids.pb.FINISHED and st["won"]
        clears += 1
        t = st["cooldown_end"]
    top = raid_milestones.milestones(info)[-1][0]
    assert sum(credited) >= top, (clears, sum(credited), top)


def test_pace_check_passes_and_catches_a_slow_pace(monkeypatch):
    """The startup check holds for the served raids, and fails as soon as the members are slower or earn fewer
    tickets."""
    gd = _gd()
    assert raids.pace_problems(gd) == []
    for raid_id in raids.RAIDS:
        info = raids.RAIDS[raid_id]
        pace = max((raids.season_pace(gd, info, t) for t in range(info.tiers)), key=lambda p: p.xp)
        assert pace.xp >= raid_milestones.milestones(info)[-1][0]
    raids._member_battles.cache_clear()
    monkeypatch.setattr(raids, "MEMBER_SESSIONS_PER_DAY", 1)  # one session a day: the heroics take a day
    try:
        assert any("TITAN" in p and "top milestone" in p for p in raids.pace_problems(gd))
    finally:
        raids._member_battles.cache_clear()
    monkeypatch.undo()
    monkeypatch.setattr(raids, "AI_TICKET_SHARE", (0.4, 1.0))  # the members' tickets before: 10 Titans heroics
    assert any("TITAN" in p and "tickets pay 10" in p for p in raids.pace_problems(gd))


def test_a_battle_takes_what_the_measured_battles_dealt():
    """attempt_share: one battle of an average member = the tier's health over (the club size the tier asks for x its
    daily attempts x its days), or over (that club size x HEROIC_SQUADS) on heroic. That is about what the battles
    measured on the device dealt on Titans tier 1 and tier 4 (test_raid_xp.OFFICIAL_BATTLE_ENDS) and on Siege on Olympus
    heroic (the battles that did not kill a titan); the tier 2 battles dealt 4x more (one stronger player), which this
    test pins too, so the rule's distance from the evidence stays visible."""
    gd = _gd()
    info = raids.RAIDS[raids.TITANS]
    for tier in (0, 3):
        dealt = statistics.mean(d for r, t, d, _ in OFFICIAL_BATTLE_ENDS if r == raids.TITANS and t == tier)
        assert raids.attempt_share(info, tier) * raids.full_clear_health(gd, info, tier) == pytest.approx(dealt, rel=0.15)
    dealt = statistics.mean(d for r, t, d, _ in OFFICIAL_BATTLE_ENDS if r == raids.TITANS and t == 1)
    assert dealt / (raids.attempt_share(info, 1) * raids.full_clear_health(gd, info, 1)) == pytest.approx(4.1, abs=0.2)
    videos = [3_982_056, 4_262_734, 3_242_970, 1_022_952, 1_189_414, 1_045_860, 903_278, 9_533_664, 559_016, 1_126_546,
              1_065_455]  # Siege on Olympus heroic battles measured on the device, no titan killed
    assert raids.attempt_share(info, 4) * raids.full_clear_health(gd, info, 4) == pytest.approx(
        statistics.median(videos), rel=0.05)


def test_member_strengths_follow_the_measured_spread():
    """The members' strengths average 1 and spread as the 27 members of the measured Ursula heroic did (the strongest
    did a quarter of the club's damage)."""
    for n in (1, 10, 27, 49):
        w = raids.member_weights(n)
        assert sum(w) / n == pytest.approx(1.0)
        assert list(w) == sorted(w, reverse=True)
    measured = raids.MEMBER_DAMAGE_SPREAD
    assert raids.member_weights(27) == pytest.approx([d / statistics.mean(measured) for d in measured])
    assert raids.member_weights(1) == (1.0,)


def test_members_progress_is_a_function_of_the_attempt_and_time():
    """Same attempt and time, same progress (no wall clock, no call history); it only grows; another attempt orders
    its members differently but takes the same total."""
    info = raids.RAIDS[raids.TITANS]
    a = [raids.members_progress(info, 4, "a", h * HOUR) for h in range(0, 49)]
    assert a == [raids.members_progress(info, 4, "a", h * HOUR) for h in range(0, 49)]
    assert a == sorted(a) and a[0] == 0.0
    b = raids.members_progress(info, 4, "b", 48 * HOUR)
    assert a[-1] == pytest.approx(b) == pytest.approx((raids.FULL_CLUB - 1) / info.spec(4).members)


@pytest.mark.parametrize(("raid_id", "tier"), CASES, ids=IDS)
async def test_the_health_bar_stands_on_a_divider_when_a_stage_falls(member, server, raid_id, tier):  # noqa: F811
    """The client fills the raid's health bar to RaidStatus.current_health and cuts it into equal parts, one per
    stage. With k of n stages down the bar ends at (n - k) / n, however much of the raid's health each stage holds
    (Ursula: 20 / 27 / 14 / 40 %), and a half-beaten stage fills half its part."""
    game, info = _game(server), raids.RAIDS[raid_id]
    now = raids.now_s()
    raids.start_in_progress(game, CLUB, info, tier, now, 1.0, 0)
    st = raids.load_state(game, CLUB, info.id)
    leader = clubs.club_leader(game, CLUB)
    stages = sorted({(e["bi"], int(e["enc"])) for e in st["enemies"]})
    assert len(stages) == info.stages
    for k, stage in enumerate(stages):
        for hp, left in ((0.5, info.stages - k - 0.5), (0.0, info.stages - k - 1)):
            for e in st["enemies"]:
                if (e["bi"], int(e["enc"])) == stage:
                    e["hp"] = hp
            shown = raids.raid_status(game, CLUB, leader, info, st, now).current_health
            assert shown == pytest.approx(left / info.stages, abs=1e-6), (k, hp)
