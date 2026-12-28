"""Test harness: an in-process server (real data dir, temp DB) plus a protocol-level client.

Most tests need the client content set (gamedata, localization, bundles: `python -m arcane_server import-client`).
Without it they skip: the `settings` / `server` / `client` fixtures skip, and so does every test marked
`requires_client_data` (tests that read gamedata, localization or the battle script directly)."""

from __future__ import annotations

import asyncio
import dataclasses
import functools
import json
import tempfile
import uuid
from datetime import UTC, datetime
from collections.abc import Callable
from functools import cache
from pathlib import Path

import pytest
import time_machine
from aiohttp import WSMsgType
from google.protobuf.message import Message

from arcane_server import app as _app_mod
from arcane_server.app import create_app
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.content import target_client_version
from arcane_server.handlers.leaderboards import active_runs as _ACTIVE_RUNS
from arcane_server.proto import serverproto_pb2 as pb

CLIENT_VERSION = target_client_version(load_settings())  # the configured release's (ARCANE_CLIENT)

# The files every client-data test reads, relative to Settings.content_dir (the set import-client installs).
CLIENT_DATA_FILES = ("asset_bundle_metadata.json", "gamedata/gamedata-static.json", "localization/Loc_English.txt")
NO_CLIENT_DATA = "needs the client content set: python -m arcane_server import-client ..."


def _module_globals() -> dict[str, int]:
    """Every arcane_server module's functions / classes (by identity) and plain constants (by value)."""
    import sys

    out = {}
    for name, mod in list(sys.modules.items()):
        if mod is None or not (name == "arcane_server" or name.startswith("arcane_server.")) or ".proto." in name:
            continue
        for k, v in list(vars(mod).items()):
            if callable(v):
                out[f"{name}.{k}"] = id(v)
            elif isinstance(v, (bool, int, float, str, tuple, frozenset)):
                try:
                    out[f"{name}.{k}"] = hash(v)
                except TypeError:
                    pass
    return out


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_setup(item):
    item._module_globals = _module_globals()
    yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    yield  # every fixture finalized (monkeypatch undone)
    before = getattr(item, "_module_globals", None)
    if before is not None:
        after = _module_globals()
        if changed := sorted(k for k in before.keys() & after.keys() if before[k] != after[k]):
            raise AssertionError(
                f"{item.nodeid} left arcane_server module globals changed: {changed}. Every later test in this worker "
                "process sees them (a leaked events.check_restriction once let a refused event tier start). Patch "
                "with the monkeypatch fixture, or unittest.mock.patch scoped to the code that needs it (a tool a "
                "test imports included), never by assigning the module attribute.")



@cache
def client_data_missing() -> tuple[str, ...]:
    """The files of the client content set that are absent (checked once per process)."""
    root = load_settings().content_dir
    return tuple(f for f in CLIENT_DATA_FILES if not (root / f).is_file())


def require_client_data() -> None:
    """Skip the calling test or fixture when the client content set is absent."""
    if client_data_missing():
        pytest.skip(NO_CLIENT_DATA)


@pytest.fixture(autouse=True)
def _fixed_club_war_ids(monkeypatch):
    """Club Conquest ids come from a fixed sequence: a war's simulated attacks draw from its id (club_war.new_id), so
    a random id made the same test win or lose its opening attacks from run to run."""
    import itertools
    import uuid

    from arcane_server.handlers import club_war

    n = itertools.count()
    monkeypatch.setattr(club_war, "new_id", lambda: str(uuid.UUID(int=next(n) + 1)))


@pytest.fixture(autouse=True)
def _gamedata_needs_client_data(monkeypatch):
    """Every test that loads gamedata skips without the content set, whether or not it is marked: a test that builds
    Gamedata itself (not through the fixtures above) would otherwise fail with FileNotFoundError on a checkout
    without the set. Mark tests `requires_client_data` anyway so they are skipped at collection, not run."""
    shared, raw = Gamedata.shared.__func__, Gamedata.raw.func

    def guarded_shared(cls, json_path):
        if not json_path.is_file():
            pytest.skip(NO_CLIENT_DATA)
        return shared(cls, json_path)

    def guarded_raw(self):
        if not self.path.is_file():
            pytest.skip(NO_CLIENT_DATA)
        return raw(self)

    monkeypatch.setattr(Gamedata, "shared", classmethod(guarded_shared))
    guarded = functools.cached_property(guarded_raw)
    guarded.__set_name__(Gamedata, "raw")
    monkeypatch.setattr(Gamedata, "raw", guarded)


def pytest_configure(config):
    config.addinivalue_line("markers", "requires_client_data: reads the client content set directly "
                            "(gamedata, localization, battle script); skipped without it")


def pytest_collection_modifyitems(config, items):
    if not client_data_missing():
        return
    skip = pytest.mark.skip(reason=NO_CLIENT_DATA)
    for item in items:
        if item.get_closest_marker("requires_client_data"):
            item.add_marker(skip)


class GameClient:
    """Speaks the client's protocol: meta + auth_token over HTTP, then RPCs over the websocket."""

    def __init__(self, http, anon_id: str, headers: dict[str, str] | None = None):
        self.http = http
        self.anon_id = anon_id
        self.headers = headers  # e.g. the Host a real client sends (the address it reached the server at)
        self.ws = None
        self.public_id = ""
        self.auth_token = ""
        self._cid = 0
        self.last_envelope: pb.ResponseEnvelope | None = None
        self.pushes: list[pb.DynamicMessage] = []  # dynamic messages of out-of-band envelopes (game.push)
        self._responses: asyncio.Queue[pb.ResponseEnvelope | str] = asyncio.Queue()
        self._pushed = asyncio.Event()
        self._reader: asyncio.Task | None = None

    async def login(self) -> "GameClient":
        env = pb.RequestEnvelope(rpc_name="auth_token", client_version=CLIENT_VERSION,
                                 payload=pb.AuthTokenRequest(auth_type=pb.ANON_ANDROID, anon_id=self.anon_id,
                                                             client_app_version="29.0").SerializeToString())
        r = await self.http.post("/auth_token", data=env.SerializeToString(), headers=self.headers)
        res = pb.ResponseEnvelope.FromString(await r.read())
        assert res.response_code == pb.OK, res.error_message
        auth = pb.AuthTokenResponse.FromString(res.payload)
        self.public_id, self.auth_token = auth.public_id, auth.auth_token
        self.ws = await self.http.ws_connect(f"/?auth_token={self.auth_token}&auth_id_type=5&client_version={CLIENT_VERSION}",
                                             headers=self.headers)
        self._reader = asyncio.get_running_loop().create_task(self._read())
        return self

    async def _read(self) -> None:
        """Reads the socket all the time, as the game does: the server's pings get their pong even while a test is
        busy between calls (unanswered for 15 s, the server drops the socket). Responses queue for call_raw, pushes
        collect in .pushes."""
        while True:
            msg = await self.ws.receive()
            if msg.type != WSMsgType.BINARY:
                self._responses.put_nowait(f"socket {msg.type.name} (code {self.ws.close_code}, {msg.extra!r})")
                self._pushed.set()
                return
            res = pb.ResponseEnvelope.FromString(msg.data)
            if res.out_of_band:
                self.pushes.extend(res.dynamic_messages)
                self._pushed.set()
            else:
                self._responses.put_nowait(res)

    async def call_raw(self, rpc_name: str, req: Message | None = None) -> pb.ResponseEnvelope:
        cid = self._cid
        self._cid += 1
        env = pb.RequestEnvelope(rpc_name=rpc_name, correlation_id=cid, auth_token=self.auth_token,
                                 client_version=CLIENT_VERSION,
                                 payload=req.SerializeToString() if req is not None else b"")
        await self.ws.send_bytes(env.SerializeToString())
        res = await self._responses.get()
        assert not isinstance(res, str), f"{rpc_name}: no response, {res}"
        assert res.correlation_id == cid
        self.last_envelope = res
        return res

    async def next_push(self, timeout: float = 5.0) -> pb.DynamicMessage:
        """The next pushed (out-of-band) dynamic message, waiting for one if none arrived yet."""
        while not self.pushes:
            assert self._responses.empty(), f"unexpected response while waiting for a push: {self._responses.get_nowait()}"
            self._pushed.clear()
            await asyncio.wait_for(self._pushed.wait(), timeout)
        return self.pushes.pop(0)

    async def call[M: Message](self, rpc_name: str, req: Message | None, response_type: type[M]) -> M:
        res = await self.call_raw(rpc_name, req)
        assert res.response_code == pb.OK, f"{rpc_name}: {res.response_code} {res.error_message}"
        return response_type.FromString(res.payload)

    async def web_start_raw(self, rpc_name: str, req: Message) -> tuple[pb.ResponseEnvelope, dict]:
        """A browser's battle start (POST /web/remote/<rpc>): the response envelope and the endpoint's JSON (the
        ticket: battle_server, battle_id, player_token)."""
        import base64

        env = pb.RequestEnvelope(rpc_name=rpc_name, correlation_id=self._cid, auth_token=self.auth_token,
                                 client_version=CLIENT_VERSION, payload=req.SerializeToString())
        self._cid += 1
        r = await self.http.post(f"/web/remote/{rpc_name}", data=env.SerializeToString())
        assert r.status == 200, f"/web/remote/{rpc_name}: HTTP {r.status}"
        body = await r.json()
        return pb.ResponseEnvelope.FromString(base64.b64decode(body["envelope"])), body

    async def web_start[M: Message](self, rpc_name: str, req: Message, response_type: type[M]) -> tuple[M, str]:
        """A browser's battle start that must succeed: its response and the battle id of its ticket."""
        res, body = await self.web_start_raw(rpc_name, req)
        assert res.response_code == pb.OK, f"{rpc_name}: {res.response_code} {res.error_message}"
        assert body["battle_id"] and body["player_token"] and body["battle_server"], body
        return response_type.FromString(res.payload), body["battle_id"]


@pytest.fixture(autouse=True)
def _test_accounts_own_every_hero(monkeypatch):
    """Fresh test accounts get every playable hero and spell, so tests can build full squads (real new accounts own
    only the tutorial heroes: game.NEW_ACCOUNT_ALL_UNITS)."""
    from arcane_server import game as g

    monkeypatch.setattr(g, "NEW_ACCOUNT_ALL_UNITS", True)


# Every test starts at this real time (time.time, datetime.now; time then runs on): results never depend on the day
# the suite runs (weekly rotations, contest days, the end of a club dungeon week). A Wednesday noon UTC, mid-week.
TEST_NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


# the game server's ping interval as the client gets it (test_boot checks it)
SERVER_PING_INTERVAL_S = _app_mod.WS_PING_INTERVAL_S


@pytest.fixture(autouse=True)
def _no_server_heartbeat(monkeypatch):
    """Test clients answer the server's pings only while they read, and a test may compute for seconds between two
    RPCs (more under a parallel full run): the server's heartbeat then closes the socket mid-test (the next RPC reads
    a closed socket). Tests run without it; test_boot checks the pings with its own short interval."""
    monkeypatch.setattr(_app_mod, "WS_PING_INTERVAL_S", None)


@pytest.fixture(autouse=True)
def _battle_results_settle():
    """A remote battle's result the server could not settle from the battle server's report (battle_settlement.py)
    fails the test: the client's own result call afterwards would hide it, but a client that never asks loses the
    result."""
    import logging

    problems: list[str] = []

    class Catch(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            problems.append(record.getMessage())

    handler = Catch(logging.WARNING)
    logger = logging.getLogger("arcane_server.battle_settlement")
    logger.addHandler(handler)
    try:
        yield
    finally:
        logger.removeHandler(handler)
    assert not problems, f"remote battle results not settled from the battle server's report: {problems}"


@pytest.fixture(autouse=True)
def _fixed_start_time():
    with time_machine.travel(TEST_NOW, tick=True):
        yield


@pytest.fixture(autouse=True)
def _identity_game_clock():
    """Each test starts and ends with game time = real time (create_app installs the server's persisted clock)
    and the special offers of a new server."""
    from arcane_server import clock
    from arcane_server.handlers import special_offers

    clock.install(clock.IDENTITY)
    special_offers.install(None)
    yield
    clock.install(clock.IDENTITY)
    special_offers.install(None)


@pytest.fixture(autouse=True)
def _no_bonus_loot_day(monkeypatch):
    """Campaign loot does not depend on the weekday the tests run on (Monday / Wednesday bonus loot, bonus_loot.py);
    tests/test_bonus_loot.py pins its own days."""
    from arcane_server import bonus_loot

    monkeypatch.setattr(bonus_loot, "active", lambda now: ())


@pytest.fixture(autouse=True)
def _no_contests(monkeypatch):
    """No leaderboard contest is running (they rotate on fixed weekly days, handlers/leaderboards.py), so battle loot
    does not depend on the day the tests run on or freeze the clock at; contest tests take the `contests` fixture."""
    from arcane_server.handlers import leaderboards

    monkeypatch.setattr(leaderboards, "active_runs", lambda game, now: [])


@pytest.fixture
def contests(monkeypatch, _no_contests):
    """Leaderboard contests run on their schedule (undoes _no_contests)."""
    from arcane_server.handlers import leaderboards

    monkeypatch.setattr(leaderboards, "active_runs", _ACTIVE_RUNS)


@pytest.fixture(autouse=True)
def _no_matchmaking_wait(monkeypatch):
    """PvP / Summoner Showdown starts answer at once (matchmaking.py holds them >= 2 s); tests/test_matchmaking.py
    covers the wait."""
    from arcane_server import matchmaking

    monkeypatch.setattr(matchmaking, "MIN_S", 0.0)


def client_text(game, key: str, params=()) -> str:
    """An inbox text as the client shows it: the English localization of `key`, string.Format'ed with `params`."""
    from arcane_server.handlers import events

    text = events.catalog(game).loc[key]
    for i, p in enumerate(params):
        text = text.replace("{" + str(i) + "}", p)
    return text


async def until_held(client) -> None:
    """Until a battle start of `client` is held by matchmaking (the popup is up): no fixed sleep."""
    import asyncio

    from arcane_server.app import GAME

    mm = client.http.app[GAME].matchmaking
    for _ in range(100_000):
        if client.public_id in mm.searching:
            return
        await asyncio.sleep(0)
    raise AssertionError("the battle start was never held")


TEST_POPULATION_SEED = 1  # every test server generates the same population (built once per process)


@pytest.fixture(autouse=True)
def _no_population_left_over():
    """Each test starts without a population: a server (create_app) installs its database's, a Game built directly
    has none (tests/synthetic_archive.py supplies a fixed one)."""
    from arcane_server import population

    population.install(population.EMPTY)
    yield
    population.install(population.EMPTY)


@pytest.fixture
def settings(tmp_path):
    """Test accounts start past the tutorial (Toggles.skip_tutorial), as every test before the tutorial existed
    assumed; tests/test_tutorial.py turns it off. The game calendar starts at real time (game_epoch None, speed 1:
    game time = real time); tests/test_game_clock.py covers the epoch and other speeds."""
    require_client_data()
    s = load_settings()
    # content_checks "stamp" as in production: run once for this code, content and toggles, then skipped (a test that
    # breaks content with a monkeypatch and expects startup to refuse sets "always"; tests/test_startup.py)
    return dataclasses.replace(s, db_path=tmp_path / "test.sqlite3", seed_player=None, game_epoch=None,
                               content_checks="stamp", population_seed=TEST_POPULATION_SEED,
                               news_art_warm=False,  # no background extraction (tests/test_news_art_warm.py turns it on)
                               # the population stays as generated (tests/test_population_growth.py turns it on);
                               # clients get the original battle script (tests/test_ai_levels.py serves the others)
                               toggles=dataclasses.replace(s.toggles, skip_tutorial=True, population_growth="off",
                                                           ai_level="original"))


@pytest.fixture
async def server(aiohttp_client, settings):
    require_client_data()
    return await aiohttp_client(create_app(settings))


@pytest.fixture
async def client(server):
    require_client_data()
    c = GameClient(server, "test-" + uuid.uuid4().hex)
    await c.login()
    yield c
    await c.ws.close()


@pytest.fixture
def battle_server(monkeypatch):
    """Remote-battle mode with a fake battle server: registrations are recorded instead of sent.
    Use `report_token(game, battle_id)` or `battle_server_reports` to play the battle server reporting a winner.
    It configures the server: request it before `server` / `client`."""
    from arcane_server import remote_battles

    monkeypatch.setenv("ARCANE_BATTLE_SERVER", "battle.test:1")
    monkeypatch.setenv("ARCANE_BATTLE_SECRET", "test-secret")
    registered: list[dict] = []

    async def fake_register(settings, battle_id, kind, bootstrap, players, report_token, ai_level="original"):
        registered.append({"battle_id": battle_id, "kind": kind, "bootstrap": bootstrap, "players": players,
                           "report_token": report_token, "ai_level": ai_level})

    monkeypatch.setattr(remote_battles, "register", fake_register)
    return registered


async def battle_server_reports(client, battle_id: str, winning_team: int = 0, stars: tuple[int, ...] = (),
                                units: tuple[tuple[int, bool, float], ...] = (),
                                activities: tuple[tuple[int, int, int], ...] = ()) -> None:
    """The battle server reporting the end of a remote battle of `client` (POST /internal/multiplayer_battle_end, as
    arcane_server.battle_server does): the winning team, the engine's stars per team, every unit's end state
    (persistent id, alive, health) and the player's trackers (activity id, tracker id, value)."""
    from arcane_server import remote_battles, remote_pve
    from arcane_server.app import GAME

    game = client.http.app[GAME]
    b = remote_pve._BATTLES.get(game, battle_id)
    token = b.report_token if b is not None else report_token(game, battle_id)
    body = pb.MultiplayerBattleEndRequest(battle_id=battle_id, winning_team_id=winning_team, end_battle_auth_token=token,
                                          team_results=[pb.MultiplayerBattleTeamResult(team_id=t, star_count=n)
                                                        for t, n in enumerate(stars)])
    for a, t, v in activities:
        body.activity_results.add(player_account_id=client.public_id, activity_def_id=a, tracker_id=t, activity_value=v)
    r = await client.http.post("/internal/multiplayer_battle_end", data=body.SerializeToString(), headers={
        **remote_battles.internal_headers(game.settings.battle_secret),
        remote_battles.UNITS_HEADER: remote_battles.encode_units(units)})
    assert r.status == 200, f"battle end report: HTTP {r.status}"


def engine_unit_results(bootstrap: bytes, alive: Callable[[pb.BattleLib_Bootstrap.Unit, int], float] = lambda u, team: 0.0
                        ) -> list[pb.UnitBattleResult]:
    """The units a battle's end reports, as the client's battle engine makes them (BattleEnded.unit_results, which the
    client sends as its result's units and the battle server as its report): one per squad unit WITH a persistent id
    in the bootstrap (a unit without one is left out: tests/test_engine_unit_results.py runs the engine), its health
    `alive(unit, team)` (0 = dead)."""
    out = []
    for p in pb.BattleLib_Bootstrap.FromString(bootstrap).players:
        for sq in p.squads:
            for u in sq.units:
                if u.persistent_id:
                    hp = alive(u, p.team_id)
                    out.append(pb.UnitBattleResult(persistent_id=u.persistent_id, is_alive=hp > 0, health_percent=hp))
    return out


async def assert_result_pending(client, rpc_name: str, req: Message) -> None:
    """A browser ends a remote battle before the battle server reported it: refused, to be retried."""
    from arcane_server import remote_pve

    res = await client.call_raw(rpc_name, req)
    assert (res.response_code, res.error_message) == (pb.ERROR, remote_pve.RESULT_PENDING), res


def human_team(registered: list[dict]) -> int:
    """The team of the human player of the battle registered last with the fake battle server."""
    bs = pb.BattleLib_Bootstrap.FromString(registered[-1]["bootstrap"])
    return int(next(p for p in bs.players if p.is_human).team_id)


async def assert_down_costs_nothing(client, monkeypatch, rpc_name: str, req: Message) -> None:
    """A browser's battle start while the battle server is down fails and leaves the player as it was (items,
    energy, saved squads)."""
    from arcane_server import remote_battles
    from arcane_server.app import GAME

    async def down(*a, **k):
        raise remote_battles.BattleServerUnavailable("down")

    monkeypatch.setattr(remote_battles, "register", down)
    game = client.http.app[GAME]

    def snapshot():
        p = game.player(client.public_id)
        return (sorted((i.id, i.count) for i in p.item_inventory), [s.SerializeToString() for s in p.squad_selections])

    before = snapshot()
    res, body = await client.web_start_raw(rpc_name, req)
    assert res.response_code == pb.ERROR and body["battle_id"] == "", res
    assert snapshot() == before


def report_token(game, battle_id: str) -> str:
    """The server-only token a battle server reports a remote battle's winner with."""
    from arcane_server.handlers import pvp

    b = pvp._PENDING.get(game, battle_id)
    assert b is not None, f"no pending battle {battle_id}"
    return b.token


def rotation_days() -> int:
    """Days for every rotating event group to come round at least once: one pass over the longest slot (in weeks: a
    slot's own groups one a week, a monthly slot six (its next run is at most 37 days away), the shared groups over
    the slots sharing them), plus two weeks. The lanes grow as events are rebuilt, so tests never hard-code it."""
    from arcane_server.handlers import events as ev

    def weeks(lane) -> int:
        shared = [s for s in lane.weekly if not s.groups]
        slotted = {g for s in lane.weekly for g in s.groups}
        own = [6 if s.monthly else len(s.groups) for s in lane.weekly if s.groups]
        rest = [g for g in lane.groups if g not in slotted]
        return max(own + [-(-len(rest) // max(len(shared), 1))])

    return 7 * (max(weeks(lane) for lane in ev.LANES) + 2)


def rotation_times(cat, start: int):
    """Game times from `start` to the end of one full rotation (rotation_days) at which the rotating lanes can differ:
    `start`, then an hour into every window change (Catalog.next_change). Searching these instead of every hour keeps
    "when does group X run" fast however long the rotation grows."""
    end = start + rotation_days() * 86400
    yield start
    t = start
    while (t := cat.next_change(t)) <= end:
        yield t + 3600


def fielded_squad(game, player: pb.Player, restriction_id: int, prefer: tuple[int, ...] = (),
                  avoid: tuple[int, ...] = (), stars: int | None = None, gear: int | None = None,
                  level: int = 70) -> list[int]:
    """Unit ids of a squad that satisfies battle restriction `restriction_id` (battle_restrictions.example_squad:
    named characters, each category filter's count, then any unit allowed; `prefer` first wherever it fits, never
    `avoid`), granted to `player` at `stars` / `gear` (default: at least the stars and gear tier the restriction asks)
    and at least `level`. Fails here, not in the battle, when the overrides break the restriction. Tokens the account
    holds above a granted character's new cap are converted at once, as the game does on its next save, so they do not
    show up in the next response."""
    from arcane_server.battle_restrictions import example_squad, required_filters, restriction_problem
    from arcane_server.inventory import convert_excess

    gd = game.gamedata
    example = example_squad(gd, restriction_id, level=level, prefer=prefer, avoid=avoid)
    assert example, f"no squad satisfies battle restriction {restriction_id}"
    r = gd.by_id("battleRestriction").get(restriction_id) or {}
    filters = [r.get("unitFilter") or {}] + [f for _, f in required_filters(r)]
    need_stars = max([1] + [int(f.get("rarity", 0)) for f in filters])
    have = {u.definition_id: u for u in player.unit_inventory}
    picked = []
    for e in example:
        u = have.get(e.definition_id) or player.unit_inventory.add(definition_id=e.definition_id)
        u.rarity = stars if stars is not None else max(u.rarity, need_stars)
        u.gear_tier = gear if gear is not None else max(u.gear_tier, e.gear_tier)
        u.level = max(u.level, level)
        picked.append(u)
    problem = restriction_problem(gd, restriction_id, picked)
    assert problem is None, f"fielded squad breaks battle restriction {restriction_id}: {problem}"
    convert_excess(gd, player)
    return [u.definition_id for u in picked]


async def tower_squad(client, game, tower_id: int, map_id: int = 0, **kw) -> list[int]:
    """fielded_squad for the current node of tower `tower_id` / map `map_id` (its battle restriction, read through
    the tower and tower_status RPCs like the client)."""
    tid = pb.TowerIdentifier(tower_id=tower_id, map_id=map_id)
    t = await client.call("tower", pb.TowerRequest(towers_def_ids=[tower_id]), pb.TowerResponse)
    st = await client.call("tower_status", pb.TowerStatusRequest(towers=[tid]), pb.TowerStatusResponse)
    tower = next(x for x in t.towers if x.def_id == tower_id)
    node = tower.maps[map_id].nodes[st.statuses[0].current_node].battle_data
    return fielded_squad(game, game.player(client.public_id), node.battle_restriction, **kw)


def event_squad(game, player: pb.Player, event_content_id: int, tier: int = 0, **kw) -> list[int]:
    """fielded_squad for tier `tier` of event `event_content_id` (the battle restriction the catalog serves)."""
    from arcane_server.handlers import events as ev

    rid = ev.catalog(game).events[event_content_id].tiers[tier].battle_node.battle_restriction
    return fielded_squad(game, player, rid, **kw)


# One scratch directory per test process, removed when the process exits (tempfile.TemporaryDirectory's finalizer).
# Every file a test helper writes outside pytest's tmp_path goes under it (scratch_dir): /tmp is a tmpfs on the test
# machines, so a directory made per call and never removed (mkdtemp) piled up into gigabytes of RAM
# (tests/test_tests_temp_files.py refuses mkdtemp / mkstemp in tests).
_SCRATCH = tempfile.TemporaryDirectory(prefix="arcane_tests_")


def scratch_dir(prefix: str) -> Path:
    """A new empty directory under this process's scratch directory (removed when the process exits)."""
    d = Path(_SCRATCH.name) / f"{prefix}{uuid.uuid4().hex[:12]}"
    d.mkdir()
    return d


def archived_player_file(public_id: str) -> Path | None:
    """One player of the population as a profile export file ({"player": ...}); None if absent."""
    from arcane_server import population

    e = next((e for e in population.players() if e["player"].get("id") == public_id), None)
    if e is None:
        return None
    out = scratch_dir("archived_") / f"{public_id}.json"
    out.write_text(json.dumps({"player": e["player"]}, ensure_ascii=False), encoding="utf-8")
    return out


LADDER_SIZE = 50


def ladder_id(i: int) -> str:
    """Public id of synthetic ladder player `i` (1-based): 0000A001, 0000A002, ..."""
    return f"0000A{i:03d}"


@cache
def ladder_blobs(gamedata_json: Path) -> tuple[bytes, ...]:
    """LADDER_SIZE synthetic players ("Player1".., ids ladder_id(i)) built from the gamedata's playable units and
    spells, serialized: player i owns 10 + i heroes at levels, stars and gear tiers that grow with i, so their power
    ratings are distinct and rise with i (a fixed ladder for PvP / KOTH / tournament tests). Built once per process."""
    from arcane_server.game import playable_spells, playable_units
    from arcane_server.gamedata import Gamedata
    from arcane_server.unit_stats import rules_for

    gd = Gamedata.shared(gamedata_json)
    rules = rules_for(gd)
    units = sorted(int(u["id"]) for u in playable_units(gd))
    spells = sorted(int(s["id"]) for s in playable_spells(gd))
    out = []
    for i in range(1, LADDER_SIZE + 1):
        p = pb.Player(id=ladder_id(i), username=f"Player{i}", level=min(90, 20 + i), creation_timestamp=1_600_000_000)
        for k, uid in enumerate(units[: 10 + i]):
            u = rules.new_unit(uid)
            u.rarity = max(u.rarity, min(7, 1 + i // 8))
            u.level = min(85, 10 + i + k % 5)
            u.gear_tier = min(10, 1 + i // 6)
            rules.refresh(u)
            p.unit_inventory.append(u)
        for sid in spells[: 2 + i // 10]:
            rules.refresh_spell(p.spell_inventory.add(definition_id=sid, level=min(10, 1 + i // 5)))
        out.append(p.SerializeToString())
    return tuple(out)


@pytest.fixture
def ladder_opponents(monkeypatch):
    """Opponents when the DB holds nobody else = the synthetic ladder (ladder_blobs), not the archived accounts and
    not the listed players of content/opponents/players.json."""
    from arcane_server import opponents

    require_client_data()
    blobs = ladder_blobs(load_settings().gamedata_json)  # the same tuple every test: opponents keeps what it derives from it
    monkeypatch.setattr(opponents, "_population_raw", lambda: blobs)
    monkeypatch.setattr(opponents, "toolkit_players", lambda game: [])
    opponents._ARCHIVED.clear()
    yield
    opponents._ARCHIVED.clear()


# --- the battle engine helper (native/cas_jit) -------------------------------------------------------------------------

REQUIRE_CAS_JIT = "ARCANE_REQUIRE_CAS_JIT"  # CI sets it: a missing build fails these tests instead of skipping them


@dataclasses.dataclass(frozen=True)
class CasJitBuild:
    helper: Path       # cas_jit for this machine (native/cas_jit/build.py host)
    test_engine: Path  # the synthetic engine (build.py guest): no game code


@pytest.fixture(scope="session")
def cas_jit() -> CasJitBuild:
    """The local cas_jit build with its synthetic test engine; skips without one (fails when REQUIRE_CAS_JIT=1)."""
    import os

    from arcane_server.battle_host.host import local_build

    build = CasJitBuild(local_build(), local_build().parents[1] / "guest" / "test_engine.so")
    missing = [p for p in (build.helper, build.test_engine) if not p.is_file()]
    if missing:
        message = f"needs the cas_jit build ({', '.join(map(str, missing))}): python native/cas_jit/build.py"
        if os.environ.get(REQUIRE_CAS_JIT) == "1":
            pytest.fail(message)
        pytest.skip(message)
    return build
