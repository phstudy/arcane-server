"""Club Conquest battle results as the client and the battle server report them: the battle engine reports a unit's end
state only when the bootstrap gives it a persistent id (conftest.engine_unit_results; the engine itself:
tests/test_engine_unit_results.py). A won attack scores for the attacker's club and beats the defense, a lost one
scores for the defender and keeps the defenders' remaining health, whichever club the player is in (one they created
or one they joined), whichever team it is, with local battles (the patched client, the single profile) or a battle server."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from conftest import GameClient, engine_unit_results, report_token
from arcane_server import battle_settlement
from arcane_server.app import GAME as GAME_KEY
from arcane_server.app import create_app
from arcane_server.handlers import club_war as cw
from arcane_server.handlers import clubs, pvp
from arcane_server.proto import serverproto_pb2 as pb

from synthetic_archive import USER_ID  # noqa: E402
from synthetic_archive import synthetic_archive  # noqa: E402,F401  (fixture)

pytestmark = pytest.mark.usefixtures("synthetic_archive")


def _game(server):
    return server.app[GAME_KEY]


def _club(game, c: GameClient) -> str:
    return clubs.membership(game, c.public_id).club_id


def _squad(game, pid: str, skip: set[int] = frozenset()) -> tuple[list[int], list[int]]:
    """The player's five strongest characters and two spells, leaving out `skip` (spent this round)."""
    p = game.player(pid)
    units = sorted((u for u in p.unit_inventory if u.definition_id in game.gamedata.by_id("unit")
                    and u.definition_id not in skip), key=lambda u: -u.power_rating)[:5]
    spells = [s.definition_id for s in p.spell_inventory if s.definition_id in game.gamedata.by_id("spell")
              and s.definition_id not in skip][:2]
    return [u.definition_id for u in units], spells


async def _player(server, kind: str) -> GameClient:
    """A player in a club they created, or one who joined a seeded club (a member's account)."""
    anon = "test-" + uuid.uuid4().hex
    if kind == "joined":
        _game(server).db.create_account(anon, public_id=USER_ID)
    c = await GameClient(server, anon).login()
    if kind == "created":
        await c.call("create_club", pb.CreateClubRequest(name=f"Made {uuid.uuid4().hex[:8]}", settings=pb.ClubSettings()),
                     pb.CreateClubResponse)
    return c


def _target(game, cid: str) -> tuple[str, dict]:
    """An enemy node the club can attack now and a defense on it."""
    st = cw._load(game, cid)
    team, d, now = cw.team_of(st, cid), cw.war_def(game), cw.now_s()
    for nid in sorted(st["nodes"]):
        alive = [x for x in cw.node_defenses(st, nid) if not x["dead"]]
        if alive and cw.attackable(st, d, team, nid, now):
            return nid, alive[0]
    raise AssertionError("no attackable defended node")


async def _start(c: GameClient, nid: str, defense: str) -> pb.ClubWarBattleStartResponse:
    game = _game_of(c)
    st = cw._load(game, _club(game, c))
    used = st["used"].get(c.public_id, {})
    units, spells = _squad(game, c.public_id, set(used.get("units", [])) | set(used.get("spells", [])))
    return await c.call("club_war_battle_start", pb.ClubWarBattleStartRequest(
        gd_node_id=nid, defense_id=defense, units=units, spells=spells, leader_unit=units[0]),
        pb.ClubWarBattleStartResponse)


def _game_of(c: GameClient):
    return c.http.server.app[GAME_KEY]


def _won(u, team) -> float:
    return 1.0 if team == 0 else 0.0  # every defender (team 1) dead


def _lost(u, team) -> float:
    return 0.0 if team == 0 else 0.5  # every attacker dead, the defenders at half health


async def _finish(c: GameClient, start: pb.ClubWarBattleStartResponse, outcome, remote: bool
                  ) -> pb.ClubWarBattleResultResponse:
    """End the battle the way it is reported: the battle server's report (remote), else the client's result with the
    engine's unit results."""
    game = _game_of(c)
    units = engine_unit_results(start.bootstrap_bytes, outcome)
    if remote:
        winner = 0 if outcome is _won else 1
        assert pvp.report_battle_outcome(game, start.battle_id, winner, report_token(game, start.battle_id),
                                         units=units)
        await battle_settlement.settled_all()
        return await c.call("club_war_battle_result", pb.ClubWarBattleResultRequest(battle_id=start.battle_id),
                            pb.ClubWarBattleResultResponse)
    return await c.call("club_war_battle_result", pb.ClubWarBattleResultRequest(battle_id=start.battle_id,
                                                                                units=units),
                        pb.ClubWarBattleResultResponse)


def _deltas(res: pb.ClubWarBattleResultResponse) -> dict[str, int]:
    return {x.club.id: x.new_score - x.old_score for x in res.score_deltas}


def _check_won(game, cid: str, x: dict, res: pb.ClubWarBattleResultResponse) -> None:
    d = cw.war_def(game)
    st = cw._load(game, cid)
    deltas = _deltas(res)
    assert deltas.pop(cid) == d["pointsForSuccessfulAttack"]  # the attacker's club scores
    assert set(deltas.values()) == {0}  # the opponent does not
    assert st["defenses"][x["id"]]["dead"]  # the defense is beaten
    assert res.num_defenses_remaining == sum(1 for y in cw.node_defenses(st, x["node"] or "-") if not y["dead"])


def _check_lost(game, cid: str, x: dict, res: pb.ClubWarBattleResultResponse) -> None:
    d = cw.war_def(game)
    st = cw._load(game, cid)
    deltas = _deltas(res)
    assert deltas.pop(cid) == 0
    assert sorted(deltas.values())[-1] == d["pointsForSuccessfulDefense"]  # the defending club scores
    y = st["defenses"][x["id"]]
    assert not y["dead"] and y["health"] == {str(u): 0.5 for u in x["units"]}  # the damage stays


@pytest.mark.parametrize("remote", [False, True], ids=["local", "battle_server"])
@pytest.mark.parametrize("kind", ["created", "joined"])
async def test_single_player_attack_results(server, request, kind, remote):
    if remote:
        request.getfixturevalue("battle_server")
    game = _game(server)
    c = await _player(server, kind)
    await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
    cid = _club(game, c)
    nid, x = _target(game, cid)
    res = await _finish(c, await _start(c, nid, x["id"]), _won, remote)
    _check_won(game, cid, x, res)
    nid, x = _target(game, cid)
    res = await _finish(c, await _start(c, nid, x["id"]), _lost, remote)
    _check_lost(game, cid, x, res)
    await c.ws.close()


@pytest.fixture
def settings(settings):
    """A war that is in BATTLE as soon as it is opened (club_war_always_on): these tests fight, they do not wait for the
    schedule (the shared war's fixture turns it off)."""
    return dataclasses.replace(settings, toggles=dataclasses.replace(settings.toggles, club_war_always_on=True))


@pytest.fixture
async def multiplayer(aiohttp_client, settings, monkeypatch, battle_server):
    s = dataclasses.replace(settings, toggles=dataclasses.replace(
        settings.toggles, club_war_always_on=False, club_war_human_opponents=True, server_played_club_members=False))
    shift = [0]
    real = cw.now_s
    monkeypatch.setattr(cw, "now_s", lambda: real() + shift[0])
    srv = await aiohttp_client(create_app(s))
    now = cw.now_s()
    length = max(cw.phases(cw.war_def(srv.app[GAME_KEY], {"def": d}))[1][-1] for d in cw.DEFS.values())
    monkeypatch.setattr(cw, "scheduled_start", lambda t, *a: (now - 60, now + length + 3600))
    return srv, shift


def _to(game, shift: list[int], phase: str) -> None:
    types, offs = cw.phases(cw.war_def(game))
    shift[0] = cw.scheduled_start(0)[0] + offs[types.index(phase)] + 60 - (cw.now_s() - shift[0])


async def _defend_front(game, c: GameClient) -> None:
    st = cw._load(game, _club(game, c))
    team, d = cw.team_of(st, _club(game, c)), cw.war_def(game)
    nid = next(n for n in sorted(st["nodes"]) if st["nodes"][n]["owner"] == team
               and cw.attackable(st, d, 3 - team, n, cw.now_s()))
    units, spells = _squad(game, c.public_id)
    await c.call("club_war_set_defense", pb.ClubWarSetDefenseRequest(
        gd_node_id=nid, unit_ids=units, spell_ids=spells, leader_unit_id=units[0]), pb.ClubWarSetDefenseResponse)


async def test_multiplayer_human_clubs_attack_results(multiplayer):
    """Two clubs their players created fight each other (battle server): each club's attack, as team 1 and as team 2,
    is settled for that club."""
    server, shift = multiplayer
    game = _game(server)
    a, b = await _player(server, "created"), await _player(server, "created")
    for c in (a, b):
        await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
        await c.call("club_war_register_member", pb.ClubWarRegisterMemberRequest(), pb.ClubWarRegisterMemberResponse)
    _to(game, shift, "PLANNING")
    for c in (a, b):
        await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
        await _defend_front(game, c)
    _to(game, shift, "BATTLE")
    st = cw._load(game, _club(game, a))
    assert {cw.team_of(st, _club(game, a)), cw.team_of(st, _club(game, b))} == {1, 2}
    for attacker, outcome, check in ((b, _lost, _check_lost), (a, _won, _check_won)):
        await attacker.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
        cid = _club(game, attacker)
        nid, x = _target(game, cid)
        res = await _finish(attacker, await _start(attacker, nid, x["id"]), outcome, remote=True)
        check(game, cid, x, res)
    for c in (a, b):
        await c.ws.close()


def _defenders(start: pb.ClubWarBattleStartResponse) -> dict[int, float]:
    """The defending units the battle is fought against, with the health each starts at."""
    bs = pb.BattleLib_Bootstrap.FromString(start.bootstrap_bytes)
    return {u.definition_id: u.health_percent for sq in bs.players[1].squads for u in sq.units}


@pytest.mark.parametrize("remote", [False, True], ids=["local", "battle_server"])
@pytest.mark.parametrize("kind", ["created", "joined"])
async def test_beaten_defenders_stay_beaten(server, request, kind, remote):
    """A defender brought to 0 in a lost attack stays dead in the next attack on that defense (it is not in the
    battle), the survivors start with the health they had left, and beating those survivors beats the defense."""
    if remote:
        request.getfixturevalue("battle_server")
    game = _game(server)
    c = await _player(server, kind)
    await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
    cid = _club(game, c)
    nid, x = _target(game, cid)
    first, rest = x["units"][0], x["units"][1:]

    def one_dead(u, team) -> float:
        return 0.0 if team == 0 or u.definition_id == first else 0.5

    start = await _start(c, nid, x["id"])
    assert _defenders(start) == {u: 1.0 for u in x["units"]}
    await _finish(c, start, one_dead, remote)
    assert cw._load(game, cid)["defenses"][x["id"]]["health"] == {str(first): 0.0, **{str(u): 0.5 for u in rest}}
    node = await c.call("club_war_node_detail", pb.ClubWarNodeDetailRequest(node_id=nid),
                        pb.ClubWarNodeDetailResponse)
    states = {s.definition_id: (s.is_alive, s.health_percent) for df in node.defenses if df.squad.id == x["id"]
              for s in df.squad.unit_states}
    assert states == {first: (False, 0.0), **{u: (True, 0.5) for u in rest}}

    start = await _start(c, nid, x["id"])
    assert _defenders(start) == {u: 0.5 for u in rest}  # the beaten one is not back at full health
    res = await _finish(c, start, _won, remote)
    _check_won(game, cid, x, res)
    await c.ws.close()
