"""The window after an import or a switch of accounts: the population is adjusted in the background (a catch-up to a
far stronger account, a drop to a weaker one: seconds on a phone), and until that is done every population player
is still the old one. A battle start against a population player waits for it (pvp.POPULATION_WAITS, within the
client's timeout for that RPC) and never meets an opponent of the old population: it gets one of the adjusted
population, or fails when the adjustment is not done in time. The launcher's pick starts the adjustment before the
game logs in.

Multiplayer (mode "strongest"): only a start the population as it is does not reach waits (pvp.must_wait): another
player's start is not held up by a newcomer's catch-up, and still meets a fitting opponent."""

from __future__ import annotations

import asyncio
import dataclasses
import threading
import typing
import uuid

import pytest
from conftest import GameClient

import arcane_server.collection_power as cp
from arcane_server import population, rpc
from arcane_server import population_growth as pg
from arcane_server.app import GAME, create_app
from arcane_server.handlers import club_war as cw
from arcane_server.handlers import clubs, pvp
from arcane_server.handlers import summoner_showdown as ss
from arcane_server.proto import serverproto_pb2 as pb

DAY = 1000


@pytest.fixture(autouse=True)
def _no_quiet_wait(monkeypatch):
    monkeypatch.setattr(pg, "QUIET_S", 0)
    monkeypatch.setattr(pg, "game_day", lambda: DAY)


@pytest.fixture(autouse=True)
def _battle_server(battle_server):
    return battle_server


@pytest.fixture(autouse=True)
def _in_a_showdown_round(monkeypatch):
    """The game calendar one hour into a Summoner Showdown round (as tests/test_summoner_showdown.py)."""
    import time

    from arcane_server import clock

    c = clock.GameClock(int(time.time()), ss._official_round(0).start + 3600, 1)
    monkeypatch.setattr(clock, "load_clock", lambda *a, **k: c)
    clock.install(c)


@dataclasses.dataclass
class Window:
    """A server whose population is being caught up with a far stronger account (held until `release`)."""

    client: GameClient
    gate: threading.Event
    strong: int
    built: list  # the followed power of the population each battle was built from
    opener: typing.Callable[[], None] | None = None  # what starts the catch-up (default: this account grows stronger)

    @property
    def game(self):
        return self.client.http.app[GAME]

    def player(self) -> pb.Player:
        return self.game.player(self.client.public_id)

    def open(self) -> None:
        """The account becomes far stronger (an import, a switch): the catch-up starts, held."""
        if self.opener is not None:
            self.opener()
        else:
            pg.follow(self.game, self.client.public_id, self.player())
        assert pg.behind()


@pytest.fixture
async def window(aiohttp_client, settings, monkeypatch):
    s = dataclasses.replace(settings, toggles=dataclasses.replace(
        settings.toggles, population_growth="current", club_war_always_on=True, club_war_min_members=False,
        club_war_human_opponents=False))
    server = await aiohttp_client(create_app(s))
    doc = population.load()
    followed = pg.followed_power(doc)
    population.install({**doc, "grown_day": DAY, "human_power": followed})  # the population follows this account
    power = {"now": followed}
    monkeypatch.setattr(cp, "collection_power", lambda gd, p: power["now"])
    gate = threading.Event()
    real = pg._adjust_player
    monkeypatch.setattr(pg, "_adjust_player", lambda *a, **k: (gate.wait(60), real(*a, **k))[1])
    built: list = []
    for mod, name in ((pvp, "pvp_bootstrap"), (ss, "_bootstrap")):
        orig = getattr(mod, name)
        monkeypatch.setattr(mod, name, lambda *a, _orig=orig, **k: (
            built.append(population.load().get("human_power")), _orig(*a, **k))[1])
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert pg.pending() is None  # nothing to adjust yet
    w = Window(c, gate, 3 * followed, built)
    power["now"] = w.strong
    yield w
    gate.set()
    if (task := pg.pending()) is not None:
        await asyncio.wait_for(task, 120)
    await c.ws.close()


def _record_builds(monkeypatch) -> list:
    """The followed power of the population each battle is built from (pvp_bootstrap, Showdown's _bootstrap)."""
    built: list = []
    for mod, name in ((pvp, "pvp_bootstrap"), (ss, "_bootstrap")):
        orig = getattr(mod, name)
        monkeypatch.setattr(mod, name, lambda *a, _orig=orig, **k: (
            built.append(population.load().get("human_power")), _orig(*a, **k))[1])
    return built


def _make(game, p: pb.Player, level: int, rarity: int, gear: int) -> None:
    """Make `p` an account of one piece: player and heroes at `level`, every hero `rarity` stars and gear tier `gear`,
    abilities at their caps."""
    from arcane_server.collection_power import scores_for
    from arcane_server.unit_stats import rules_for

    rules = rules_for(game.gamedata)
    p.level = level
    for u in p.unit_inventory:
        u.level, u.rarity, u.gear_tier = level, rarity, gear
        rules.unlock_abilities(u)
        for i, cap in enumerate(rules.ability_caps(u)):
            if i < len(u.ability_level):
                u.ability_level[i] = cap
        rules.refresh(u)
    p.collection_power = scores_for(game.gamedata).player(p)


_OLD_TOP: dict = {}


def _grown_for_an_old_top(game, power: int) -> dict:
    """The server's population grown for the strongest human so far ("OLDTOP01", collection power `power`), built
    once per process."""
    key = (population.load().get("seed"), power)
    if key not in _OLD_TOP:
        doc = pg.adjust(population.load(), game.gamedata, power, DAY, catch_up=True)
        _OLD_TOP[key] = {**doc, "humans": {"OLDTOP01": [power, DAY]}}
    return _OLD_TOP[key]


@pytest.fixture
async def mp(aiohttp_client, settings, monkeypatch, request):
    """Multiplayer (mode "strongest"; server-played friends on, so friendly brawls meet the population too): A is a
    young account (heroes level 10, 2 stars, gear tier 2); the population
    follows the strongest human so far (1.5 times A's collection power); `request.param` "other": the Window plays A while
    a newcomer B, a top account, starts the catch-up; "self": the Window plays B, the newcomer itself."""
    from arcane_server.config import load_toggles

    t = dataclasses.replace(load_toggles("multiplayer", {}), skip_tutorial=True, population_growth="strongest", server_played_friends=True,
                            club_war_always_on=True, club_war_min_members=False, club_war_human_opponents=False)
    server = await aiohttp_client(create_app(dataclasses.replace(settings, profile="multiplayer", toggles=t)))
    game = server.app[GAME]
    a = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    b = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    for c in (a, b):
        _make(game, game.player(c.public_id), 10, 2, 2)
        game.save(c.public_id)
    population.install(_grown_for_an_old_top(game, game.player(a.public_id).collection_power * 3 // 2))
    gate = threading.Event()
    real = pg._adjust_player
    monkeypatch.setattr(pg, "_adjust_player", lambda *a, **k: (gate.wait(60), real(*a, **k))[1])
    for c in (a, b):
        await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert pg.pending() is None  # both weaker than the strongest so far: nothing to adjust

    def newcomer() -> None:  # B turns out a top account (an import): its login starts the catch-up
        from arcane_server.unit_stats import MAX_RARITY

        p = game.player(b.public_id)
        _make(game, p, 90, MAX_RARITY, 10)
        game.save(b.public_id)
        pg.follow(game, b.public_id, p)

    w = Window(a if request.param == "other" else b, gate, 0, _record_builds(monkeypatch), newcomer)
    yield w
    gate.set()
    if (task := pg.pending()) is not None:
        await asyncio.wait_for(task, 300)
    for c in (a, b):
        await c.ws.close()


def _squad(p: pb.Player, n: int = 5) -> tuple[list[int], list[int]]:
    units = [u.definition_id for u in sorted(p.unit_inventory, key=lambda u: -u.power_rating)[:n]]
    return units, [s.definition_id for s in p.spell_inventory][:2]


async def _pvp(w: Window):
    units, spells = _squad(w.player())
    return await w.client.call_raw("pvp_find_match", pb.PvpFindMatchRequest(
        units=units, spells=spells, leader_unit=units[0]))


async def _koth(w: Window):
    lobby = await w.client.call("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
    units, spells = _squad(w.player())
    w.open()
    return await w.client.call_raw("koth_battle_start", pb.KothBattleStartRequest(
        units=units, spells=spells, leader_unit=units[0], opponent_rank=lobby.opponents[0].rank))


async def _koth_challenge(w: Window):
    units, spells = _squad(w.player())
    enemy = next(e["player"]["id"] for e in population.players())
    return await w.client.call_raw("koth_challenge_battle_start", pb.KothChallengeBattleStartRequest(
        enemy_player_id=enemy, units=units, spells=spells, leader_unit=units[0]))


async def _showdown(w: Window):
    p = w.player()
    p.level = 40
    r = ss.active_round(w.game.settings.toggles, ss._now())
    for u in p.unit_inventory:
        if u.definition_id in r.season().units:
            u.rarity, u.gear_tier = max(u.rarity, 3), max(u.gear_tier, 3)
    w.game.save(w.client.public_id)
    ident = pb.LimitedTimeArenaIdentifier(definition_id=r.definition_id, start_time=ss.clock.to_real(r.start))
    await w.client.call("limited_time_arena_registration", pb.LimitedTimeArenaRegistrationRequest(
        arena_definition_id=r.definition_id, start_time=ss.clock.to_real(r.start)),
        pb.LimitedTimeArenaRegistrationResponse)
    units = [u.definition_id for u in p.unit_inventory if ss.eligible(u, r)][:5]
    spells = [s.definition_id for s in p.spell_inventory if s.definition_id in r.season().spells][:2]
    w.open()
    return await w.client.call_raw("limited_time_arena_battle_start", pb.LimitedTimeArenaBattleStartRequest(
        limited_time_arena=ident, units=units, spells=spells, leader_unit=units[0]))


async def _brawl(w: Window):
    friends = await w.client.call("friends_list", pb.FriendsListRequest(), pb.FriendsListResponse)
    friend = next(f.profile.id for f in friends.friends if f.status == pb.FRIEND)
    challenge = await w.client.call("modify_social_pvp_invite", pb.ModifySocialPvpInviteRequest(
        opponent_id=friend, action=pb.CHALLENGE_INVITE), pb.ModifySocialPvpInviteResponse)
    units, _ = _squad(w.player())
    w.open()
    return await w.client.call_raw("social_pvp_match", pb.SocialPvpMatchRequest(
        units=units, leader_unit=units[0], challenge_id=challenge.challenge_id))


async def _club_war(w: Window):
    game = w.game
    await w.client.call("create_club", pb.CreateClubRequest(name="Window Club", settings=pb.ClubSettings()),
                        pb.CreateClubResponse)
    await w.client.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)
    club = clubs.membership(game, w.client.public_id).club_id
    st, d, now = cw._load(game, club), cw.war_def(game), cw.now_s()
    nid, x = next((n, x) for n in sorted(st["nodes"]) if cw.attackable(st, d, 1, n, now)
                  for x in cw.node_defenses(st, n) if not x["dead"])
    units, spells = _squad(w.player())
    w.open()
    return await w.client.call_raw("club_war_battle_start", pb.ClubWarBattleStartRequest(
        gd_node_id=nid, defense_id=x["id"], units=units, spells=spells, leader_unit=units[0]))


STARTS = {
    "pvp_find_match": _pvp,
    "koth_battle_start": _koth,
    "koth_challenge_battle_start": _koth_challenge,
    "limited_time_arena_battle_start": _showdown,
    "social_pvp_match": _brawl,
    "club_war_battle_start": _club_war,
}
OPENS_ITSELF = {"koth_battle_start", "limited_time_arena_battle_start", "social_pvp_match", "club_war_battle_start"}
FAILED = {"pvp_find_match": pb.FAILED_ae72, "limited_time_arena_battle_start": pb.FAILED_ae72}


def test_every_battle_start_against_an_opponent_waits_for_the_population():
    """The one list (pvp.POPULATION_WAITS) names every RPC whose answer starts a battle against an opponent, each
    tested here, and each wait fits the client's timeout for it."""
    starts = set()
    for name, spec in rpc.REGISTRY.items():
        resp = typing.get_type_hints(spec.handler).get("return")
        fields = {f.name for f in getattr(getattr(resp, "DESCRIPTOR", None), "fields", ())}
        if {"bootstrap_bytes", "opponent"} <= fields:
            starts.add(name)
    assert starts == set(pvp.POPULATION_WAITS) == set(STARTS), (
        "a new battle start against an opponent: add it to pvp.POPULATION_WAITS (wait with pvp.population_ready or "
        "pvp.search before reading the opponent) and to STARTS here")
    timeouts = {"social_pvp_match": 126.0, "koth_challenge_battle_start": 7.0}
    assert all(wait <= timeouts.get(name, 20.0) - 2 for name, wait in pvp.POPULATION_WAITS.items())


async def _until_population_held() -> None:
    for _ in range(100_000):
        if pg._TALK["held"]:
            return
        await asyncio.sleep(0)
    raise AssertionError("the battle start never waited for the population")


@pytest.mark.parametrize("name", list(STARTS))
async def test_a_start_in_the_window_meets_the_adjusted_population(window, monkeypatch, name):
    """Started while the catch-up runs: the start waits, and its opponent comes from the caught-up population (the
    waits made long, so the real catch-up on a loaded machine never decides it; their limits are checked above)."""
    for k in pvp.POPULATION_WAITS:
        monkeypatch.setitem(pvp.POPULATION_WAITS, k, 300.0)
    w = window
    if name not in OPENS_ITSELF:
        w.open()
    start = asyncio.ensure_future(STARTS[name](w))
    await _until_population_held()
    for _ in range(200):
        await asyncio.sleep(0)
    assert not start.done() and pg.behind() and not w.built  # no battle built from the old population
    w.gate.set()
    env = await start
    assert env.response_code == pb.OK, (name, env.response_code)
    assert w.built and set(w.built) == {w.strong}  # built from the population that follows the strong account


@pytest.mark.parametrize("name", list(STARTS))
async def test_a_start_that_cannot_wait_long_enough_fails(window, monkeypatch, name):
    """The adjustment not done within the wait: the start fails (the player tries again), it never meets an opponent
    of the old population."""
    monkeypatch.setitem(pvp.POPULATION_WAITS, name, 0.0)
    w = window
    if name not in OPENS_ITSELF:
        w.open()
    env = await STARTS[name](w)
    assert pg.behind() and not w.built
    if name in FAILED:
        res = {"pvp_find_match": pb.PvpFindMatchResponse,
               "limited_time_arena_battle_start": pb.LimitedTimeArenaBattleStartResponse}[name].FromString(env.payload)
        assert env.response_code == pb.OK and res.result == FAILED[name]
    else:
        assert env.response_code != pb.OK


async def test_the_adjustment_goes_on_while_a_start_waits(window, monkeypatch):
    """The waiting start does not count as client talk: the adjustment is not parked behind it (with the quiet
    period after the client's last RPC it would wait until the start's own timeout, then fail it)."""
    monkeypatch.setattr(pg, "QUIET_S", 3600.0)
    monkeypatch.setitem(pvp.POPULATION_WAITS, "pvp_find_match", 300.0)
    w = window
    w.open()
    start = asyncio.ensure_future(_pvp(w))
    await _until_population_held()
    w.gate.set()
    try:
        env = await asyncio.wait_for(start, 60)
    finally:
        monkeypatch.setattr(pg, "QUIET_S", 0)
    res = pb.PvpFindMatchResponse.FromString(env.payload)
    assert res.result == pb.SUCCESS_ae72 and set(w.built) == {w.strong}


async def test_the_launchers_pick_starts_the_catch_up_before_the_game_logs_in(aiohttp_client, settings, monkeypatch):
    """account_picker.choose (the launcher's Start with another account, or one just imported): the population
    starts following it at once, while the game is still loading, not at its first login."""
    s = dataclasses.replace(settings, host="127.0.0.1", account_picker=True, toggles=dataclasses.replace(
        settings.toggles, population_growth="current"))
    server = await aiohttp_client(create_app(s))
    doc = population.load()
    followed = pg.followed_power(doc)
    population.install({**doc, "grown_day": DAY, "human_power": followed})
    power = {"now": followed}
    monkeypatch.setattr(cp, "collection_power", lambda gd, p: power["now"])
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await c.ws.close()
    for _ in range(1000):
        if not server.app[GAME].connections:
            break
        await asyncio.sleep(0)
    power["now"] = 3 * followed  # e.g. a stronger export of it was imported
    gate = threading.Event()
    real = pg._adjust_player
    monkeypatch.setattr(pg, "_adjust_player", lambda *a, **k: (gate.wait(60), real(*a, **k))[1])
    r = await server.post("/offline/accounts/select", json={"id": c.public_id})
    assert r.status == 200, await r.text()
    assert pg.behind()  # before any login
    gate.set()
    await pg.pending()
    assert population.load()["human_power"] == 3 * followed


async def test_a_club_war_made_in_the_window_fights_the_adjusted_defenders(window):
    """Club Conquest made while the population still follows a weak account (the war is made at once in
    single-player, when the club's screens first ask for it): its defenses name the defenders' heroes, which are read
    from the population when the battle starts, so after the catch-up they fight at the adjusted strength."""
    w = window
    game = w.game
    w.gate.set()
    weak = w.strong // 30
    cp.collection_power = (lambda gd, p: weak)  # restored by the fixture's monkeypatch
    pg.follow(game, w.client.public_id, w.player())
    await pg.pending()
    weak_levels = {e["player"]["id"]: {int(u["definitionId"]): int(u.get("level", 1)) for u in e["player"].get("unitInventory", [])}
                   for e in population.players()}
    w.gate.clear()
    cp.collection_power = (lambda gd, p: w.strong)
    await w.client.call("create_club", pb.CreateClubRequest(name="Window Club", settings=pb.ClubSettings()),
                        pb.CreateClubResponse)
    w.open()
    await w.client.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)  # made from the weak population
    club = clubs.membership(game, w.client.public_id).club_id
    st, d, now = cw._load(game, club), cw.war_def(game), cw.now_s()
    nid, x = next((n, x) for n in sorted(st["nodes"]) if cw.attackable(st, d, 1, n, now)
                  for x in cw.node_defenses(st, n) if not x["dead"])
    w.gate.set()
    await pg.pending()
    units, spells = _squad(w.player())
    start = await w.client.call("club_war_battle_start", pb.ClubWarBattleStartRequest(
        gd_node_id=nid, defense_id=x["id"], units=units, spells=spells, leader_unit=units[0]),
        pb.ClubWarBattleStartResponse)
    bs = pb.BattleLib_Bootstrap.FromString(start.bootstrap_bytes)
    now_levels = {e["player"]["id"]: {int(u["definitionId"]): int(u.get("level", 1)) for u in e["player"].get("unitInventory", [])}
                  for e in population.players()}
    theirs = [(u.definition_id, u.level) for sq in bs.players[1].squads for u in sq.units]
    owner = x["owner"]
    assert theirs and all(now_levels[owner][uid] == lv for uid, lv in theirs), (
        owner, theirs, [now_levels[owner].get(u) for u, _ in theirs], [weak_levels[owner].get(u) for u, _ in theirs])
    assert sum(lv for _, lv in theirs) > sum(weak_levels[owner][uid] for uid, _ in theirs)


@pytest.mark.parametrize("mp", ["other"], indirect=True)
@pytest.mark.parametrize("name", list(STARTS))
async def test_multiplayer_another_players_start_is_not_held_by_a_newcomers_catch_up(mp, name):
    """While a newcomer's catch-up runs, another player's start goes ahead with the population as it is (it was made
    for the strongest human so far, who is stronger than this player), and meets a fitting opponent."""
    w = mp
    if name not in OPENS_ITSELF:
        w.open()
    env = await asyncio.wait_for(STARTS[name](w), 30)  # the catch-up stays held: nothing to wait for
    assert pg.behind() and env.response_code == pb.OK, (name, env.response_code)
    assert w.built and set(w.built) == {pg.followed_power(population.load())}  # the population as it was
    if name == "pvp_find_match":  # one of the five the arena's pick would offer it with no newcomer at all
        res = pb.PvpFindMatchResponse.FromString(env.payload)
        gd, me = w.game.gamedata, w.player()
        units, spells = _squad(me)
        target = pvp.pvp_target(pvp.attack_squad(gd, me, units, spells, units[0]).power,
                                int(me.pvp_score.current_season_score))
        pool = pvp.opponents.rivals(w.game, me.id)
        best = sorted(pool, key=lambda p: (abs(pvp.pvp_squad(gd, p).power - target), p.id))[:5]
        assert res.result == pb.SUCCESS_ae72 and res.opponent.id in {p.id for p in best}


@pytest.mark.parametrize("mp", ["self"], indirect=True)
@pytest.mark.parametrize("name", list(STARTS))
async def test_multiplayer_the_newcomer_beyond_the_population_waits_for_its_catch_up(mp, monkeypatch, name):
    """The newcomer's own start is beyond what the population as it is reaches: it waits, and its battle is built
    from the caught-up population (the waits made long: the real catch-up to a top account takes seconds here)."""
    for k in pvp.POPULATION_WAITS:
        monkeypatch.setitem(pvp.POPULATION_WAITS, k, 300.0)
    w = mp
    if name not in OPENS_ITSELF:
        w.open()
    start = asyncio.ensure_future(STARTS[name](w))
    await _until_population_held()
    for _ in range(200):
        await asyncio.sleep(0)
    assert not start.done() and pg.behind() and not w.built
    old = pg.followed_power(population.load())
    w.gate.set()
    env = await asyncio.wait_for(start, 300)
    assert env.response_code == pb.OK, (name, env.response_code)
    assert w.built and all(b > old for b in w.built)  # the population that follows the newcomer


@pytest.mark.parametrize("mp", ["other"], indirect=True)
async def test_a_battle_started_before_the_population_changes_ends_normally(mp):
    """A battle built from the population as it was, ended after the catch-up installed a new one: its result
    counts against the same opponent (the battle keeps its own copy of the opponent's squad: the bootstrap)."""
    from conftest import report_token

    w = mp
    w.open()
    env = await asyncio.wait_for(_pvp(w), 30)
    m = pb.PvpFindMatchResponse.FromString(env.payload)
    before = pb.BattleLib_Bootstrap.FromString(m.bootstrap_bytes)
    w.gate.set()
    await asyncio.wait_for(pg.pending(), 300)  # the new population is installed mid-battle
    assert pvp.report_battle_outcome(w.game, m.battle_id, 0, report_token(w.game, m.battle_id))  # the battle server
    await pvp.battle_settlement.settled_all()
    res = await w.client.call("multiplayer_battle_result", pb.MultiplayerBattleResultRequest(battle_id=m.battle_id),
                              pb.MultiplayerBattleResultResponse)
    assert res.is_winner and res.opponent.id == m.opponent.id and res.pvp_score.current_season_score > 0
    assert before.players[1].squads  # (what the battle was fought with came with its start)


@pytest.mark.parametrize("mp", ["other"], indirect=True)
async def test_a_tournament_lobby_seen_before_the_population_changes(mp):
    """The lobby listed opponents of the population as it was; the start comes after the catch-up installed a new
    one: it fights the same opponent as it is now (its battle is built from the new population), or the client is
    told to pick again (KOTH_*_CHANGED, its own refresh) when the lobby no longer holds."""
    w = mp
    lobby = await w.client.call("koth_lobby", pb.KothLobbyRequest(), pb.KothLobbyResponse)
    opp = lobby.opponents[0]
    units, spells = _squad(w.player())
    w.open()
    w.gate.set()
    await asyncio.wait_for(pg.pending(), 300)
    new = pg.followed_power(population.load())
    env = await w.client.call_raw("koth_battle_start", pb.KothBattleStartRequest(
        opponent_id=opp.profile.id, units=units, spells=spells, leader_unit=units[0], opponent_rank=opp.rank,
        opponent_squad_units=[u.definition_id for u in opp.units]))
    assert env.response_code in (pb.OK, pb.KOTH_OPPONENT_SQUAD_CHANGED, pb.KOTH_PLAYER_RANK_HAS_CHANGED)
    if env.response_code == pb.OK:
        assert w.built == [new]
    else:
        assert not w.built
