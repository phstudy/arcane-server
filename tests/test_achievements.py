"""Achievements (the Quests screen's Lifetime tab): operator-defined lifetime quests (content/live/achievements.json),
progressed by the same events as the daily quests, claimed once per account."""

from __future__ import annotations

from live_fixture import fill

from arcane_server import live_content
from arcane_server.app import GAME
from arcane_server.handlers import inbox_store
from arcane_server.proto import serverproto_pb2 as pb

ACH = {"kind": "open_pack", "activity": {"definition_id": "9300000000000001", "name": "TEST_ACH_NAME",
                                         "description": "TEST_ACH_DESC", "required_value": "2",
                                         "rewards": [{"id": "31", "count": "5"}]}}


def _lifetime(game, public_id) -> list[pb.PlayerActivity]:
    return [a for a in game.player(public_id).activities if a.type == pb.LIFETIME_PLAYER_ACTIVITY]


def test_shipped_achievements_are_empty():
    assert live_content.achievements() == []


async def test_an_achievement_is_handed_out_progressed_and_claimed_once(client, monkeypatch):
    from arcane_server.rpc import Session

    game = client.http.server.app[GAME]
    fill(monkeypatch, achievements=[ACH])
    session = Session(client.public_id, game)
    inbox_store.refresh_daily_activities(session)
    [a] = _lifetime(game, client.public_id)
    assert (a.definition_id, a.required_value, a.current_value) == (9300000000000001, 2, 0)
    env = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=a.definition_id))
    assert env.response_code == pb.BAD_REQUEST  # not complete
    inbox_store.record_activity(session, "open_pack")
    inbox_store.record_activity(session, "open_pack")
    session.save()
    assert _lifetime(game, client.public_id)[0].current_value == 2
    res = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=a.definition_id),
                            pb.ClaimActivityResponse)
    assert [(i.id, i.count) for i in res.inventory_delta.items] == [(31, 5)]
    inbox_store.refresh_daily_activities(session)
    assert not _lifetime(game, client.public_id)  # claimed once per account


def test_an_achievement_of_an_unknown_kind_is_a_startup_problem(server, monkeypatch):
    fill(monkeypatch, achievements=[dict(ACH, kind="no_such_kind")])
    assert any("no_such_kind" in p for p in inbox_store.achievement_problems())
