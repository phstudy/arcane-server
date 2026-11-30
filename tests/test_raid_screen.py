# ruff: noqa: F811  (the `member` fixture is imported from test_raids)
"""The raid screen (club raid details, SUMMARY tab) after a raid ends, as the client decides it (tests/client_model.py):
a status the screen shows must not hold a timer that has already run out, or the client reloads the screen over and
over (it flickered between the loading spinner and an empty page after a won raid). Every raid, both profiles, every
way a raid ends."""

from __future__ import annotations

import dataclasses

import pytest

from client_model import raid_summary_mode, raid_summary_reloads
from arcane_server import clock
from arcane_server.config import Toggles
from arcane_server.handlers import clubs, raids
from arcane_server.proto import serverproto_pb2 as pb
from test_raids import CLUB_ID, USER_ID, _battle, _fund, _game, _refresh, _start, _train_squad, member  # noqa: F401

CLUB = CLUB_ID


def _profile(game, profile: str) -> None:
    """The toggles of `profile`; multiplayer = the original rules (cooldowns, officers, daily attempts)."""
    if profile == "multiplayer":
        mp = {f.name: f.metadata["multiplayer"] for f in dataclasses.fields(Toggles)}
        mp.update(game_speed=1, server_played_club_members=False)
        game.settings = dataclasses.replace(game.settings, toggles=dataclasses.replace(game.settings.toggles, **mp))


async def _summary_status(member, raid_id: int) -> pb.RaidStatus | None:
    """What the client asks when the raid screen opens."""
    res = await member.call("get_raid_status", pb.GetRaidStatusRequest(
        raid_ids=[raid_id], get_unit_spell_status=True, initialize_milestones=True), pb.GetRaidStatusResponse)
    return next((s for s in res.raid_status if s.raid_id == raid_id), None)


async def _win(member, game, raid_id: int, attempt: str) -> pb.RaidBattleEndResponse:
    """Beat tier 1 the way a player does: battles until every boss has fallen (squad refreshed before each)."""
    info = raids.RAIDS[raid_id]
    end = None
    for _ in range(20):
        st = raids.load_state(game, CLUB, raid_id)
        if st["state"] != pb.IN_PROGRESS:
            break
        _refresh(game, USER_ID, raid_id)
        bi = -1
        if info.raid_type == pb.NON_SEQUENTIAL:
            bi = next(e["bi"] for e in st["enemies"] if e["hp"] > raids.DEAD)
        end = await _battle(member, game, raid_id, 0, attempt, bi, kill=True, spells=False)
    assert raids.load_state(game, CLUB, raid_id)["state"] == pb.FINISHED
    return end


@pytest.mark.parametrize("ending", ["won_unclaimed", "won_claimed", "forfeited", "expired"])
@pytest.mark.parametrize("profile", ["single", "multiplayer"])
@pytest.mark.parametrize("raid_id", sorted(raids.RAIDS), ids=lambda r: raids.RAIDS[r].key)
async def test_raid_screen_after_a_raid_ends_settles(member, server, raid_id, profile, ending):
    game = _game(server)
    _profile(game, profile)
    _train_squad(member, game)
    _fund(game, CLUB, raid_id, 0)
    started = await _start(member, raid_id, 0)
    assert not raid_summary_reloads(started, clock.real_now())
    won = ending.startswith("won")
    if won:
        end = await _win(member, game, raid_id, started.attempt_id)
        # the battle-progress screen draws the boss health from this status, then opens the raid screen again
        assert end.raid_status.current_health == pytest.approx(0.0)
        assert not raid_summary_reloads(end.raid_status, clock.real_now())
        pending = (await member.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(),
                                     pb.GetPendingRewardsResponse)).pending_rewards
        assert [r.raid_id for r in pending] == [raid_id]
        if ending == "won_claimed":
            await member.call("claim_pending_raid_reward", pb.ClaimRewardRequest(reward_id=pending[0].id),
                              pb.ClaimRewardResponse)
    elif ending == "forfeited":
        res = await member.call("forfeit_raid", pb.ForfeitRaidRequest(attempt_id=started.attempt_id),
                                pb.ForfeitRaidResponse)
        assert not raid_summary_reloads(res.raid_status, clock.real_now())
    else:  # the raid's time runs out
        st = raids.load_state(game, CLUB, raid_id)
        st["end"] = st["last_tick"] = clock.now() - 1
        raids.save_state(game, CLUB, raid_id, st)

    status = await _summary_status(member, raid_id)
    assert not raid_summary_reloads(status, clock.real_now())
    # only a won raid rests, and only with cooldowns (multiplayer): ON COOLDOWN with its countdown, else START RAID
    resting = won and profile == "multiplayer"
    assert raid_summary_mode(status) == ("cooldown" if resting else "unstarted")
    if resting:
        assert status.end_time > clock.real_now()
        st = raids.load_state(game, CLUB, raid_id)
        st["cooldown_end"] = clock.now() - 1  # the cooldown is over
        raids.save_state(game, CLUB, raid_id, st)
        status = await _summary_status(member, raid_id)
        assert not raid_summary_reloads(status, clock.real_now())
        assert raid_summary_mode(status) == "unstarted"
    # the raid select list and the home tile read the same statuses
    every = await member.call("get_raid_status", pb.GetRaidStatusRequest(), pb.GetRaidStatusResponse)
    assert not any(raid_summary_reloads(s, clock.real_now()) for s in every.raid_status)
    # START RAID: without the tickets the club cannot pay; with them the raid runs again
    ticket = raids.RAIDS[raid_id].ticket
    clubs.club_inventory_add(game, CLUB, ticket, -clubs.club_inventory_count(clubs.load_club(game, CLUB), ticket))
    env = await member.call_raw("start_raid", pb.StartRaidRequest(raid_id=raid_id, tier_index=0))
    assert env.response_code != pb.OK
    assert raid_summary_mode(await _summary_status(member, raid_id)) == "unstarted"
    _fund(game, CLUB, raid_id, 0)
    again = await _start(member, raid_id, 0)
    assert raid_summary_mode(again) == "in_progress" and again.attempt_id != started.attempt_id
