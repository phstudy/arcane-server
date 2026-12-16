"""Club milestones of the tower events (the CLUB tab of TOWER EVENT MILESTONES).

The original's rule (EVENT_MILESTONE_INFO_BODY, "CLUB MILESTONE RULES"): "Event Tower XP collected by all club members
will be added together for the club's total XP. Players may only earn points for ONE club per event. Club members that
have switched into the club during the event will not have their XP counted towards the club total. Players will not
be able to continue collecting club milestone rewards if they leave the club mid-event"; EVENT_MILESTONE_REWARD_
INELIGIBLE_CLUB: "... not a member of the club that you were in when the event began". Measured on the device (a
Rapunzel run): get_event_milestone_rewards lists the 50 members with their Event Tower XP (amount_earned, zeros
included), status club_points = their sum, stamped_public_club_id = the player's club. The client counts a club reward
claimable only while stamped_public_club_id equals the player's club.

Here:
- a member counts for a run's club iff it is in that club and joined it no later than the run began
  (`stamped_club`): joining or switching mid-run, or leaving, ends it for that run (no state needed: a move sets a new
  joined_at);
- human members' Event Tower XP is credited to their club as they earn it (`credit`, from the three tower event
  battle paths), so the club keeps it when they leave and the multiplayer profile counts every real member;
- server-played members (Toggles.server_played_club_members) earn a seeded run total (AI_RUN_RANGE, our estimate)
  in proportion to the elapsed part of the run (`ai_points`): a pure function of (club, member, tower, run, time), so
  the total does not depend on how often it is looked at;
- each club reward is collected once per run by each eligible member (the claimed set is the player's), through
  claim_event_milestone_reward {is_club_reward: true}; unclaimed reached ones are granted when the run has ended
  (`resolve_due`, with the personal ones in events.resolve_expired_milestones).

Reachability (`reach`, `reach_report`): the top club thresholds (about 1.4 million) need about 28,000 Event Tower XP
from each of 50 members, near a player's personal top (33,000) for everyone; a club measured on the device stood at
304,990 about half way through its run. A full roster of server-played members alone reaches the first 10 of 20 club
milestones on a low run, the player's own XP adds one or two; the rest stay out of reach (reported at startup, not
forced). `content_problems` (startup) checks what must hold: tables that rise, the first milestones within a full
roster's low run, member totals within what a run's free energy can earn.

State (clubs kv store, JSON):
  scope=<club id>,   key="tower_club:<tower>:<run>"  {"members": {player: xp}}  (human members' credited XP)
  scope=<player id>, key="tower_club:<tower>:<run>"  {"claimed": [ids]}
"""

from __future__ import annotations

import logging
import math
import random
from dataclasses import dataclass
from typing import TYPE_CHECKING

from arcane_server.handlers import clubs
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game

log = logging.getLogger(__name__)

# A server-played member's Event Tower XP over a whole run (estimate), drawn uniformly: from the minimum active clubs
# asked of each member (4,500 points per player and tower, 2021-09) to 18,000, whose mean (11,250) is the mean of a
# club measured on the device (6,100 over its 50 members, about half way through the run) scaled to the run's end by
# the free energy left (energy is what limits the XP: its top members' 16,870 was about what the first day's energy
# allows, `free_run_xp`). Floors give XP in tens.
AI_RUN_RANGE = (4_500, 18_000)
XP_STEP = 10
FULL_ROSTER = clubs.MAX_ROSTER - 1  # server-played members beside the player in a full club (its XP comes on top)
REACHABLE_SD = 2  # a milestone counts as reachable when a full roster's expected run less this many sd reaches it


def _key(tower_id: int, run: int) -> str:
    return f"tower_club:{tower_id}:{run}"


def _run(t: pb.TowerEvent) -> int:
    from arcane_server.handlers.events import run_key

    return run_key(t.begin_timestamp)


def stamped_club(game: Game, player_id: str, begin: int) -> str:
    """The club `player_id` earns for in a run that began at `begin`: its club if it was in it when the run began,
    else none ("" : joined or switched during the run, or no club)."""
    m = clubs.membership(game, player_id)
    return m.club_id if m is not None and m.joined_at <= begin else ""


def credit(game: Game, player_id: str, t: pb.TowerEvent, xp: int) -> None:
    """A human earned `xp` Event Tower XP in tower event `t`'s run: its club's total grows (if it earns for one)."""
    club_id = stamped_club(game, player_id, t.begin_timestamp)
    if xp <= 0 or not club_id:
        return
    key = _key(t.content_id, _run(t))
    st = clubs.kv_get_json(game, club_id, key, None) or {"members": {}}
    st["members"][player_id] = int(st["members"].get(player_id, 0)) + xp
    clubs.kv_put_json(game, club_id, key, st)


def ai_run_total(club_id: str, player_id: str, tower_id: int, run: int) -> int:
    """A server-played member's Event Tower XP at the end of a run (AI_RUN_RANGE, seeded)."""
    lo, hi = AI_RUN_RANGE
    return random.Random(f"{club_id}:{player_id}:{tower_id}:{run}").randint(lo // XP_STEP, hi // XP_STEP) * XP_STEP


def ai_points(club_id: str, player_id: str, t: pb.TowerEvent, at: int | None) -> int:
    """What a server-played member has earned by `at` (None: the run's end): its run total in proportion to the
    elapsed part of the run, in whole floors' tens."""
    total = ai_run_total(club_id, player_id, t.content_id, _run(t))
    if at is None or at >= t.end_timestamp:
        return total
    span = max(1, t.end_timestamp - t.begin_timestamp)
    frac = min(1.0, max(0.0, (at - t.begin_timestamp) / span))
    return int(total * frac) // XP_STEP * XP_STEP


def member_points(game: Game, club_id: str, t: pb.TowerEvent, at: int | None) -> dict[str, int]:
    """Every member's Event Tower XP for the club in this run: the humans' credited XP (members who left keep
    theirs in the total), the server-played members' simulated XP (those in the club since the run began)."""
    st = clubs.kv_get_json(game, club_id, _key(t.content_id, _run(t)), None) or {}
    out = {pid: int(v) for pid, v in (st.get("members") or {}).items()}
    for pid in clubs.server_played_members(game, club_id):
        if stamped_club(game, pid, t.begin_timestamp) == club_id:
            out[pid] = out.get(pid, 0) + ai_points(club_id, pid, t, at)
    return out


def club_points(game: Game, club_id: str, t: pb.TowerEvent, at: int | None) -> int:
    return sum(member_points(game, club_id, t, at).values()) if club_id else 0


def _claimed(game: Game, player_id: str, t: pb.TowerEvent) -> set[int]:
    st = clubs.kv_get_json(game, player_id, _key(t.content_id, _run(t)), None) or {}
    return set(st.get("claimed") or ())


def _set_claimed(game: Game, player_id: str, t: pb.TowerEvent, claimed: set[int]) -> None:
    clubs.kv_put_json(game, player_id, _key(t.content_id, _run(t)), {"claimed": sorted(claimed)})


def fill_status(game: Game, player_id: str, table: pb.EventMilestoneRewardTable, t: pb.TowerEvent, now: int,
                st: pb.EventMilestoneRewardStatus) -> None:
    """The club part of a tower's EventMilestoneRewardStatus (as measured on the device: stamped club, club_points,
    club_rewards)."""
    club_id = stamped_club(game, player_id, t.begin_timestamp)
    claimed = _claimed(game, player_id, t)
    st.stamped_public_club_id = club_id
    st.club_points = club_points(game, club_id, t, now)
    for r in table.club_rewards:
        st.club_rewards.add(id=r.id, required_value=r.required_value, claimed=r.id in claimed)


def fill_table(game: Game, player_id: str, t: pb.TowerEvent, now: int, table: pb.EventMilestoneRewardTable,
               res: pb.GetEventMilestoneRewardsResponse) -> None:
    """get_event_milestone_rewards' club part: claimed flags, the stamped club and its members' XP (every member of
    the player's club, zeros included, most first: as measured on the device)."""
    claimed = _claimed(game, player_id, t)
    for r in table.club_rewards:
        r.claimed = r.id in claimed
    club_id = stamped_club(game, player_id, t.begin_timestamp)
    res.stamped_public_club_id = club_id
    res.club_members.extend(club_member_rows(game, player_id, t, now))


def _profile(game: Game, player_id: str) -> pb.PlayerProfileSimple:
    """A member's row as measured on the device: id, name, level, avatar, frame; no club fields
    and no collection power."""
    prof = clubs.member_profile(game, player_id)
    prof.ClearField("collection_power")
    return prof


def club_member_rows(game: Game, player_id: str, t: pb.TowerEvent, now: int) -> list[pb.EventMilestoneRewardClubMemberEntry]:
    m = clubs.membership(game, player_id)
    if m is None:
        return []
    points = member_points(game, m.club_id, t, now)
    rows = [pb.EventMilestoneRewardClubMemberEntry(player=_profile(game, x.public_id), amount_earned=points.get(x.public_id, 0))
            for x in clubs.club_members(game, m.club_id)]
    rows.sort(key=lambda r: (-r.amount_earned, r.player.username))
    return rows


def claimable(game: Game, player_id: str, table: pb.EventMilestoneRewardTable, t: pb.TowerEvent, reward_id: int,
              now: int) -> pb.EventMilestoneReward:
    """The club reward `reward_id` if the player may collect it now; RpcError otherwise."""
    from arcane_server.rpc import RpcError

    reward = next((r for r in table.club_rewards if r.id == reward_id), None)
    if reward is None:
        raise RpcError(pb.NOT_FOUND, f"club milestone reward {reward_id}")
    club_id = stamped_club(game, player_id, t.begin_timestamp)
    if not club_id:
        raise RpcError(pb.BAD_REQUEST, "not a member of the club the player was in when the event began")
    if reward_id in _claimed(game, player_id, t):
        raise RpcError(pb.BAD_REQUEST, f"club milestone reward {reward_id} already claimed")
    have = club_points(game, club_id, t, now)
    if have < reward.required_value:
        raise RpcError(pb.BAD_REQUEST, f"club milestone reward {reward_id} needs {reward.required_value}, club has {have}")
    return reward


def mark_claimed(game: Game, player_id: str, t: pb.TowerEvent, ids: set[int]) -> None:
    _set_claimed(game, player_id, t, _claimed(game, player_id, t) | ids)


def resolve_due(game: Game, player_id: str, table: pb.EventMilestoneRewardTable,
                t: pb.TowerEvent) -> list[pb.EventMilestoneReward]:
    """The club rewards of an ended run the player could still collect (in the club it earned for, every member's
    XP at the run's end), marked claimed: the original's automatic claim of an ended event's milestones."""
    club_id = stamped_club(game, player_id, t.begin_timestamp)
    if not club_id:
        return []
    points, claimed = club_points(game, club_id, t, None), _claimed(game, player_id, t)
    due = [r for r in table.club_rewards if r.id not in claimed and r.required_value <= points]
    if due:
        mark_claimed(game, player_id, t, {r.id for r in due})
    return due


# --- reachability ------------------------------------------------------------------------------------------------


def ai_run_stats() -> tuple[float, float]:
    """(mean, variance) of one server-played member's run total (ai_run_total)."""
    lo, hi = AI_RUN_RANGE[0] // XP_STEP, AI_RUN_RANGE[1] // XP_STEP
    n = hi - lo + 1
    return (lo + hi) / 2 * XP_STEP, (n * n - 1) / 12 * XP_STEP * XP_STEP


def free_run_xp(game: Game, tower: pb.Tower, point: int, run_seconds: int) -> int:
    """The most Event Tower XP (`point`) one player earns in a run on free energy (a full tank, then its regeneration;
    no gem refills): every tier cleared once, the rest on the floor that gives the most XP per energy."""
    from arcane_server import energy

    nodes = [n.battle_data for m in tower.maps for n in m.nodes]
    ec = energy.constants_for(game.gamedata, int(nodes[0].entry_cost_id)) if nodes else None
    if ec is None:
        return 0
    left = (int(ec["levelConstants"][0]["generatedCap"])
            + run_seconds // int(ec["generatedFrequencySeconds"]) * int(ec["generatedAmount"]))
    xp, best = 0, 0.0
    for b in nodes:
        pts = sum(int(r.count) for r in b.possible_rewards if r.item_id == point)
        xp += pts
        left -= int(b.entry_cost_count)
        best = max(best, pts / max(1, int(b.entry_cost_count)))
    return xp + int(max(0, left) * best)


def run_seconds() -> int:
    """A tower event run's length (game seconds): the official calendar's tower slots (events.CALENDAR)."""
    from arcane_server.handlers.events import CALENDAR

    return min(s.days for s in CALENDAR["tower"]) * 86400


@dataclass(frozen=True)
class Reach:
    tower_id: int
    expected: int  # a full roster's expected run total
    low: int  # less REACHABLE_SD standard deviations
    thresholds: tuple[int, ...]
    free_run_xp: int  # one player's most on free energy

    @property
    def reached(self) -> int:
        """How many club milestones the low run reaches."""
        return sum(need <= self.low for need in self.thresholds)


def reach(game: Game) -> list[Reach]:
    """Per tower event: what a full roster of server-played members (FULL_ROSTER at AI_RUN_RANGE, without the player's
    own XP) earns in a run against its club thresholds."""
    from arcane_server.handlers import events

    cat = events.catalog(game)
    mean, var = ai_run_stats()
    out = []
    for tid, t in sorted(cat.tower_events.items()):
        table = cat.milestones.get(t.milestone_reward_table_id)
        if table is None:
            continue
        expected = FULL_ROSTER * mean
        out.append(Reach(tid, round(expected), round(expected - REACHABLE_SD * math.sqrt(FULL_ROSTER * var)),
                         tuple(int(r.required_value) for r in table.club_rewards),
                         free_run_xp(game, cat.tower_defs[tid], table.milestone_point_item_id, run_seconds())))
    return out


def reach_report(game: Game) -> list[str]:
    """One line per tower: the milestones a full roster reaches in a run and those out of its reach, with numbers."""
    out = []
    for r in reach(game):
        if not r.thresholds:
            continue
        line = (f"tower {r.tower_id}: {FULL_ROSTER} server-played members earn {r.expected} Event Tower XP a run (low "
                f"{r.low}): {r.reached} of {len(r.thresholds)} club milestones")
        if r.reached < len(r.thresholds):
            line += f"; out of reach from {r.thresholds[r.reached]} up to the top {r.thresholds[-1]}"
        out.append(line)
    return out


# A full roster's low run gets at least half of every tower's club milestones (our floor: the measured club had 7 of
# 20 about half way through its run; the rest may stay out of reach: reach_report).
MUST_REACH = 10


def content_problems(game: Game) -> list[str]:
    """Every tower event has a club table that rises; a full roster's low run reaches its first MUST_REACH
    milestones; a member's most (AI_RUN_RANGE) is within one run of free energy. Logs reach_report."""
    from arcane_server.handlers import events

    cat = events.catalog(game)
    problems = []
    for tid, t in sorted(cat.tower_events.items()):
        table = cat.milestones.get(t.milestone_reward_table_id)
        needs = [int(r.required_value) for r in table.club_rewards] if table is not None else []
        if not needs:
            problems.append(f"tower {tid}: no club milestones")
            continue
        if any(b <= a for a, b in zip(needs, needs[1:])):
            problems.append(f"tower {tid}: club milestone thresholds {needs} do not rise")
        if [r.id for r in table.club_rewards] != list(range(len(needs))):
            problems.append(f"tower {tid}: club milestone ids are not 0..{len(needs) - 1}")
    for line in reach_report(game):  # what stays out of reach is reported, not a problem
        log.info("tower club milestones: %s", line)
    for r in reach(game):
        if r.thresholds and r.reached < min(MUST_REACH, len(r.thresholds)):
            problems.append(f"tower {r.tower_id}: a full club's low run ({r.low}) reaches {r.reached} club milestones, "
                            f"fewer than {MUST_REACH}")
        if AI_RUN_RANGE[1] > r.free_run_xp:
            problems.append(f"tower {r.tower_id}: a server-played member's most ({AI_RUN_RANGE[1]}) is more than a run's "
                            f"free energy earns ({r.free_run_xp})")
    return problems
