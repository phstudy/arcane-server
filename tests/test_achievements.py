"""Achievements & built-in Lifetime quests (the Quests screen's Lifetime tab):
- Built-in lifetime quests (content/home/lifetime_quests.json): chained per line, state-derived progress counts
  retroactively for existing players, each stage claimed once per account.
- Operator achievements (content/live/achievements.json): optional extras progressed by daily-quest kinds."""

from __future__ import annotations

import pytest
from live_fixture import fill

from arcane_server import lifetime_quests, live_content
from arcane_server.app import GAME
from arcane_server.handlers import inbox_store
from arcane_server.proto import serverproto_pb2 as pb

ACH = {"kind": "open_pack", "activity": {"definition_id": "9300000000000001", "name": "TEST_ACH_NAME",
                                         "description": "TEST_ACH_DESC", "required_value": "2",
                                         "rewards": [{"id": "31", "count": "5"}]}}
MALEFICENT_TOKEN = 2493484969130575


def _lifetime(game, public_id) -> list[pb.PlayerActivity]:
    return [a for a in game.player(public_id).activities if a.type == pb.LIFETIME_PLAYER_ACTIVITY]


def _by_id(game, public_id, def_id: int) -> pb.PlayerActivity | None:
    return next((a for a in _lifetime(game, public_id) if a.definition_id == def_id), None)


def test_shipped_achievements_are_empty():
    assert live_content.achievements() == []


def test_original_lifetime_quests_pass_startup_check():
    assert inbox_store.achievement_problems() == []
    assert len(lifetime_quests.lines()) == 16
    assert len(lifetime_quests.all_stages()) == 109


async def test_an_achievement_is_handed_out_progressed_and_claimed_once(client, monkeypatch):
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    fill(monkeypatch, achievements=[ACH])
    session = Session(client.public_id, game)
    inbox_store.refresh_daily_activities(session)
    a = _by_id(game, client.public_id, 9300000000000001)
    assert a is not None and (a.definition_id, a.required_value, a.current_value) == (9300000000000001, 2, 0)
    env = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=a.definition_id))
    assert env.response_code == pb.BAD_REQUEST  # not complete
    inbox_store.record_activity(session, "open_pack")
    inbox_store.record_activity(session, "open_pack")
    session.save()
    assert _by_id(game, client.public_id, 9300000000000001).current_value == 2
    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=a.definition_id),
                            pb.ClaimActivityResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(31, 5)]
    inbox_store.refresh_daily_activities(session)
    assert _by_id(game, client.public_id, 9300000000000001) is None  # claimed once per account


async def test_original_lifetime_quests_count_existing_state_and_chain_stages(client):
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    session = Session(client.public_id, game)
    session.player.level = 12
    session.save()

    inbox_store.refresh_daily_activities(session)
    assert len(_lifetime(game, client.public_id)) == len(lifetime_quests.lines())

    level_line = next(ln for ln in lifetime_quests.lines() if ln.name == "reach_player_level")
    s1, s2 = level_line.stages[0].activity, level_line.stages[1].activity
    a1 = _by_id(game, client.public_id, s1.definition_id)
    assert a1 is not None and a1.current_value == 12 and a1.required_value == 5

    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=s1.definition_id),
                            pb.ClaimActivityResponse)
    got = dict((i.id, i.count) for i in res.inventory_delta.items)
    assert got[31] == 5 and got[MALEFICENT_TOKEN] == 1
    assert _by_id(game, client.public_id, s1.definition_id) is None
    a2 = _by_id(game, client.public_id, s2.definition_id)
    assert a2 is not None and a2.current_value == 12 and a2.required_value == 10


async def test_event_counted_lifetime_line_carries_progress_across_stages(client):
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    session = Session(client.public_id, game)
    inbox_store.refresh_daily_activities(session)

    packs_line = next(ln for ln in lifetime_quests.lines() if ln.name == "open_packs")
    s1, s2 = packs_line.stages[0].activity, packs_line.stages[1].activity
    inbox_store.record_activity(session, "open_pack", 7)
    session.save()
    assert _by_id(game, client.public_id, s1.definition_id).current_value == 7

    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=s1.definition_id),
                      pb.ClaimActivityResponse)
    a2 = _by_id(game, client.public_id, s2.definition_id)
    assert a2 is not None and a2.current_value == 7 and a2.required_value == 10


def test_an_achievement_of_an_unknown_kind_is_a_startup_problem(server, monkeypatch):
    fill(monkeypatch, achievements=[dict(ACH, kind="no_such_kind")])
    assert any("no_such_kind" in p for p in inbox_store.achievement_problems())


async def test_imported_account_continues_from_existing_lifetime_stages(client):
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    session = Session(client.public_id, game)
    # Seed the player with mid-line lifetime stages as an imported account would have (Lv 70 at 68/70, Arena Master).
    level_line = next(ln for ln in lifetime_quests.lines() if ln.name == "reach_player_level")
    pvp_line = next(ln for ln in lifetime_quests.lines() if ln.name == "pvp_league")
    lv70 = pb.PlayerActivity()
    lv70.CopyFrom(level_line.stages[-1].activity)
    lv70.current_value = 68
    master = pb.PlayerActivity()
    master.CopyFrom(pvp_line.stages[12].activity)
    session.player.level = 68
    session.player.activities.extend([lv70, master])
    session.save()

    inbox_store.refresh_daily_activities(session)

    got_lv70 = _by_id(game, client.public_id, lv70.definition_id)
    assert got_lv70 is not None and got_lv70.current_value == 68 and got_lv70.required_value == 70
    assert _by_id(game, client.public_id, master.definition_id) is not None
    for earlier in level_line.stages[:-1]:
        assert _by_id(game, client.public_id, earlier.activity.definition_id) is None
    for earlier in pvp_line.stages[:12]:
        assert _by_id(game, client.public_id, earlier.activity.definition_id) is None


@pytest.mark.parametrize("rpc_name, req, response", [
    ("player", pb.PlayerRequest(), pb.PlayerResponse),  # refreshes the quests itself
    ("count_unread_inbox_messages", pb.InboxUnreadCountRequest(), pb.InboxUnreadCountResponse),  # does not
])
async def test_state_derived_lifetime_progress_is_pushed_after_the_rpc(client, rpc_name, req, response):
    """The client holds the lifetime quests it was told: progress that comes from the player's state (here its level)
    reaches it in the response of the next RPC, however that RPC treats the quests."""
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    session = Session(client.public_id, game)
    session.player.level = 2
    session.save()
    inbox_store.refresh_daily_activities(session)
    level_line = next(ln for ln in lifetime_quests.lines() if ln.name == "reach_player_level")
    s1 = level_line.stages[0].activity
    assert _by_id(game, client.public_id, s1.definition_id).current_value == 2

    session = Session(client.public_id, game)
    session.player.level = 6
    session.save()
    await client.call(rpc_name, req, response)
    pushed = [pb.PlayerActivity.FromString(d.payload) for d in client.last_envelope.dynamic_messages
              if d.type == pb.PLAYER_ACTIVITY_DYNAMIC_MESSAGE]
    assert [(a.definition_id, a.current_value) for a in pushed if a.definition_id == s1.definition_id] == [
        (s1.definition_id, 6)]
    assert _by_id(game, client.public_id, s1.definition_id).current_value == 6
