"""Remote PvP-style battles count when the battle server reports their end, also when the client never asks for the
result (it missed the end: still reloading after a reconnect when the battle server closed the battle); a client that
does ask later gets the same result, counted once (battle_settlement.py)."""

from __future__ import annotations

import pytest
from conftest import battle_server_reports, report_token

from arcane_server import battle_settlement, remote_battles
from arcane_server.app import GAME
from arcane_server.handlers import pvp
from arcane_server.proto import serverproto_pb2 as pb


@pytest.fixture(autouse=True)
def _battle_server(battle_server):
    return battle_server


@pytest.fixture(autouse=True)
def _ladder_only(ladder_opponents):
    return


def game(client):
    return client.http.app[GAME]


def player(client) -> pb.Player:
    return game(client).player(client.public_id)


def squad(p: pb.Player) -> tuple[list[int], list[int]]:
    units = [u.definition_id for u in sorted(p.unit_inventory, key=lambda u: -u.power_rating)[:5]]
    return units, [s.definition_id for s in p.spell_inventory[:2]]


async def arena_match(client) -> pb.PvpFindMatchResponse:
    units, spells = squad(player(client))
    return await client.call("pvp_find_match", pb.PvpFindMatchRequest(
        units=units, spells=spells, leader_unit=units[0], squad_save=pb.BattleSquadSaveInfo(game_mode=4)),
        pb.PvpFindMatchResponse)


def test_every_remote_battle_kind_settles_with_a_registered_result_rpc():
    assert battle_settlement.problems() == []
    with pytest.raises(ValueError, match="RESULT_RPC"):
        battle_settlement.check_kind("raid")


async def test_a_result_from_a_battle_server_on_other_code_is_refused(client):
    """A protocol-1 battle server sends survivors as star_count: refused (409, how to fix) instead of mis-scored."""
    m, g = await arena_match(client), game(client)
    body = pb.MultiplayerBattleEndRequest(battle_id=m.battle_id, winning_team_id=0,
                                          end_battle_auth_token=report_token(g, m.battle_id),
                                          team_results=[pb.MultiplayerBattleTeamResult(team_id=0, star_count=5)])
    r = await client.http.post("/internal/multiplayer_battle_end", data=body.SerializeToString(),
                               headers={remote_battles.SECRET_HEADER: g.settings.battle_secret})
    assert r.status == 409 and "same release" in await r.text()
    assert pvp._PENDING.get(g, m.battle_id).winner_team is None


async def test_arena_win_counts_without_the_clients_result_call(client):
    await client.call("pvp_lobby", pb.PvpLobbyRequest(), pb.PvpLobbyResponse)
    m = await arena_match(client)
    await battle_server_reports(client, m.battle_id, 0)
    await battle_settlement.settled_all()
    ps = player(client).pvp_score
    assert ps.current_season_score == 20 and ps.daily_battle_count == 1  # bronze III win: +20
    # the client asking later gets that result; it is not counted again
    res = await client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=m.battle_id),
                            pb.MultiplayerBattleResultResponse)
    assert res.is_winner and res.pvp_score.current_season_score == 20 and res.opponent.id == m.opponent.id
    assert player(client).pvp_score.current_season_score == 20 and player(client).pvp_score.daily_battle_count == 1
    again = await client.call_raw("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=m.battle_id))
    assert again.response_code == pb.NOT_FOUND


async def test_a_result_call_racing_the_settlement_gets_the_settled_result(client):
    await client.call("pvp_lobby", pb.PvpLobbyRequest(), pb.PvpLobbyResponse)
    m = await arena_match(client)
    await battle_server_reports(client, m.battle_id, 0)  # settling now, in the background
    res = await client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=m.battle_id),
                            pb.MultiplayerBattleResultResponse)
    assert res.is_winner and res.pvp_score.current_season_score == 20
    assert player(client).pvp_score.daily_battle_count == 1


async def test_tournament_win_counts_without_the_clients_result_call(client):
    lobby = await client.call("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
    units, spells = squad(player(client))
    opp = lobby.opponents[0]
    start = await client.call("koth_battle_start", pb.KothBattleStartRequest(
        opponent_id=opp.profile.id, units=units, spells=spells, leader_unit=units[0], opponent_rank=opp.rank,
        squad_save=pb.BattleSquadSaveInfo(game_mode=8), opponent_squad_units=[u.definition_id for u in opp.units]),
        pb.KothBattleStartResponse)
    old = player(client).koth_rank
    await battle_server_reports(client, start.battle_id, 0)
    await battle_settlement.settled_all()
    assert player(client).koth_rank == opp.rank < old
    res = await client.call("koth_battle_result", pb.KothBattleResultRequest(battle_id=start.battle_id),
                            pb.KothBattleResultResponse)
    assert (res.new_rank, res.rank_delta) == (opp.rank, old - opp.rank)
    assert pvp.pending_battle(game(client), start.battle_id, client.public_id) is None


async def test_an_arena_result_shows_the_pvp_takeovers_pack(client, monkeypatch):
    """During a PvP takeover (content/live) the arena result carries its pack art (the results' reward widget)."""
    from live_fixture import TAKEOVER, fill

    fill(monkeypatch, takeovers=[TAKEOVER])
    await client.call("pvp_lobby", pb.PvpLobbyRequest(), pb.PvpLobbyResponse)
    m = await arena_match(client)
    await battle_server_reports(client, m.battle_id, 0)
    res = await client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=m.battle_id),
                            pb.MultiplayerBattleResultResponse)
    assert res.pvp_takeover_response.pvp_pack_asset == "test_takeover/pack"
