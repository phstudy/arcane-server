"""Tests for free-agent population recruitment and English rule-based AI club chat (ai_social.py)."""

from __future__ import annotations

import copy
import dataclasses
import random
import uuid

import pytest

from arcane_server import ai_social, population
from arcane_server.app import GAME, create_app
from arcane_server.config import load_settings, load_toggles
from arcane_server.db import Database
from arcane_server.game import DEFAULT_AVATAR
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import clubs
from arcane_server.proto import serverproto_pb2 as pb
from conftest import GameClient

pytestmark = pytest.mark.requires_client_data


@pytest.fixture(autouse=True)
def _fast_deterministic_ai_chat(monkeypatch):
    ai_social.reset_runtime_state()
    ai_social.set_backend(None)
    ai_social.set_rng(random.Random(12345))
    monkeypatch.setattr(ai_social, "REPLY_DELAY_RANGE", (0.0, 0.0))
    monkeypatch.setattr(ai_social, "SECOND_REPLY_DELAY_RANGE", (0.0, 0.0))
    yield
    ai_social.set_backend(None)
    ai_social.set_rng(None)
    ai_social.reset_runtime_state()


def _game(server):
    return server.app[GAME]


async def _read_ai_chat_push(client: GameClient, ai_ids: set[str], predicate=None) -> pb.ChatMessage:
    """Drain all scheduled AI tasks first, then read the matching CHAT_DYNAMIC_MESSAGE already queued."""
    await ai_social.drain_tasks()
    for _ in range(20):
        dm = await client.next_push()
        if dm.type == pb.CHAT_DYNAMIC_MESSAGE:
            m = pb.ChatMessage.FromString(dm.payload)
            if m.player_id in ai_ids and m.message_type == pb.USER_CHAT_MESSAGE:
                if predicate is None or predicate(m):
                    return m
    raise AssertionError("expected AI chat push was not received")


def test_old_database_backfills_free_agents_only_when_enabled(tmp_path):
    """Loading a database from before free agents adds them once from its own seed, only when asked
    (population.wants_free_agents); without it the database is left as it was."""
    gd = Gamedata.shared(load_settings().gamedata_json)
    db = Database(tmp_path / "legacy.sqlite3")
    legacy = population.generate(gd, 77, include_free_agents=False)
    db.conn.execute("CREATE TABLE IF NOT EXISTS population (seed INTEGER NOT NULL, doc BLOB NOT NULL)")
    db.conn.execute("INSERT INTO population(seed, doc) VALUES (?, ?)", (77, population._blob(legacy)))
    db.conn.commit()

    plain = population.stored(db, gd, 77)
    assert len(plain["players"]) == sum(population.CLUB_SIZES) and not plain.get(population.FREE_AGENTS_KEY)

    loaded = population.stored(db, gd, 77, include_free_agents=True)
    free = [e for e in loaded["players"] if e["club"] is None]
    assert loaded[population.FREE_AGENTS_KEY] is True
    assert len(free) == population.FREE_AGENT_COUNT
    assert all("z" in e for e in free)
    again = population.stored(db, gd, 77, include_free_agents=True)  # stored once, never added twice
    assert again["players"] == loaded["players"]
    assert population.stored(db, gd, 77)["players"] == loaded["players"]
    db.close()


def test_free_agents_follow_the_profile():
    """Single-player rules want free agents, multiplayer does not."""
    assert population.wants_free_agents(load_toggles("single", {}))
    assert not population.wants_free_agents(load_toggles("multiplayer", {}))


async def test_multiplayer_old_db_does_not_backfill_free_agents(aiohttp_client, settings, tmp_path):
    """Multiplayer profile (server_played_club_members=False, solo_club_rules=False) must never backfill or
    generate clubless free-agent players on an existing database."""
    gd = Gamedata.shared(settings.gamedata_json)
    db_path = tmp_path / "mp.sqlite3"
    db = Database(db_path)
    legacy = population.generate(gd, 88, include_free_agents=False)
    db.conn.execute("CREATE TABLE IF NOT EXISTS population (seed INTEGER NOT NULL, doc BLOB NOT NULL)")
    db.conn.execute("INSERT INTO population(seed, doc) VALUES (?, ?)", (88, population._blob(legacy)))
    db.conn.commit()
    db.close()

    mp_settings = dataclasses.replace(settings, db_path=db_path, population_seed=88,
                                      toggles=load_toggles("multiplayer", {}))
    server = await aiohttp_client(create_app(mp_settings))
    c = await GameClient(server, "mp-" + uuid.uuid4().hex).login()
    await c.call("find_clubs", pb.FindClubsRequest(), pb.FindClubsResponse)

    doc = population.load()
    assert len(doc["players"]) == sum(population.CLUB_SIZES)
    assert not any(e["club"] is None for e in doc["players"])
    assert not doc.get(population.FREE_AGENTS_KEY)

    check_db = Database(db_path)
    on_disk = population.stored(check_db, gd, 88)
    assert len(on_disk["players"]) == sum(population.CLUB_SIZES)
    check_db.close()
    await c.ws.close()


async def test_open_player_club_recruits_free_agents_and_grows(client, server, monkeypatch):
    """A newly created OPEN club recruits an initial wave of free agents on view, posts an English greeting,
    grows over time, and never immediately re-recruits a kicked AI member."""
    game = _game(server)
    base_now = clubs.now_s()
    monkeypatch.setattr(clubs, "now_s", lambda: base_now)

    before_free = set(clubs.free_agent_ids(game))
    assert len(before_free) == population.FREE_AGENT_COUNT

    created = await client.call("create_club", pb.CreateClubRequest(
        name="Fresh Open Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id
    assert len(created.club.roster) == 1

    got = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    await ai_social.drain_tasks()
    assert len(got.club.roster) == 1 + clubs.AI_RECRUIT_INITIAL
    ai_ids = [e.player.id for e in got.club.roster if e.player.id != client.public_id]
    assert set(ai_ids) <= before_free
    assert not (set(ai_ids) & set(clubs.free_agent_ids(game)))

    history = clubs.chat_history(game, game.player(client.public_id))
    user_lines = [m for m in history if m.message_type == pb.USER_CHAT_MESSAGE]
    assert any(m.player_id in ai_ids and "Fresh Open Club" in m.message for m in user_lines)

    kicked_id = ai_ids[0]
    await client.call("kick_club_member", pb.KickClubMemberRequest(player_id=kicked_id), pb.KickClubMemberResponse)
    assert kicked_id in clubs.free_agent_ids(game)
    assert kicked_id in clubs.kv_get_json(game, cid, clubs.AI_KICKED_KEY, [])

    monkeypatch.setattr(clubs, "now_s", lambda: base_now + clubs.AI_RECRUIT_INTERVAL_S + 10)
    later = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    later_ids = {e.player.id for e in later.club.roster}
    assert len(later_ids) > len(ai_ids)
    assert kicked_id not in later_ids


async def test_request_and_invite_only_clubs_respect_policy(client, server):
    """REQUEST clubs receive pending AI join requests instead of auto-joining; INVITE_ONLY clubs stay empty."""
    game = _game(server)
    req_club = await client.call("create_club", pb.CreateClubRequest(
        name="Approval Club", settings=pb.ClubSettings(invite_policy=pb.REQUEST_INVITE_POLICY)),
        pb.CreateClubResponse)
    got = await client.call("get_club", pb.ClubRequest(id=req_club.club.id), pb.ClubResponse)
    assert len(got.club.roster) == 1
    assert len(got.club.invites) == clubs.AI_RECRUIT_PENDING_REQUESTS
    applicant = got.club.invites[0].player_id
    assert applicant in clubs.free_agent_ids(game)

    approved = await client.call("approve_invite_to_club", pb.ApproveClubInviteRequest(
        club_id=req_club.club.id, player_id=applicant), pb.ApproveClubInviteResponse)
    assert applicant in {e.player.id for e in approved.club.roster}

    await client.call("kick_club_member", pb.KickClubMemberRequest(player_id=client.public_id),
                      pb.KickClubMemberResponse)
    priv = await client.call("create_club", pb.CreateClubRequest(
        name="Private Club", settings=pb.ClubSettings(invite_policy=pb.INVITE_ONLY_INVITE_POLICY)),
        pb.CreateClubResponse)
    got_priv = await client.call("get_club", pb.ClubRequest(id=priv.club.id), pb.ClubResponse)
    assert len(got_priv.club.roster) == 1 and not got_priv.club.invites


async def test_ai_clubmates_reply_in_english_and_support_custom_backend(client, server):
    """Player chat in club channel triggers an asynchronous English reply from an AI clubmate; custom ChatBackend
    is used when installed and falls back cleanly when it returns None."""
    game = _game(server)
    created = await client.call("create_club", pb.CreateClubRequest(
        name="Chatty Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id
    got = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    await ai_social.drain_tasks()
    ai_ids = {e.player.id for e in got.club.roster if e.player.id != client.public_id}
    assert ai_ids

    await client.call("send_message", pb.ChatMessage(message="hey everyone, ready for raid?",
                                                     channel_type=pb.CLUB_CHANNEL), pb.ChatMessageResponse)
    reply = await _read_ai_chat_push(client, ai_ids)
    assert reply.message and reply.channel_name == cid

    class _StubBackend:
        async def generate(self, persona: ai_social.Persona, ctx: ai_social.ChatContext) -> str | None:
            return f"Custom reply from {persona.username} about {ctx.intent}"

    ai_social.reset_runtime_state()
    ai_social.set_backend(_StubBackend())
    await client.call("send_message", pb.ChatMessage(message="can anyone donate gear?", channel_type=pb.CLUB_CHANNEL),
                      pb.ChatMessageResponse)
    custom_reply = await _read_ai_chat_push(client, ai_ids, lambda m: m.message.startswith("Custom reply from "))
    assert "donation" in custom_reply.message


async def test_ai_chat_toggle_off_silences_ai(aiohttp_client, settings, tmp_path):
    """With Toggles.ai_chat=False, AI clubmates do not reply to club chat."""
    off = dataclasses.replace(settings, db_path=tmp_path / "quiet.sqlite3",
                              toggles=dataclasses.replace(settings.toggles, ai_chat=False))
    server = await aiohttp_client(create_app(off))
    game = server.app[GAME]
    c = await GameClient(server, "quiet-" + uuid.uuid4().hex).login()
    created = await c.call("create_club", pb.CreateClubRequest(
        name="Quiet Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    await c.call("get_club", pb.ClubRequest(id=created.club.id), pb.ClubResponse)
    await c.call("send_message", pb.ChatMessage(message="hello?", channel_type=pb.CLUB_CHANNEL),
                 pb.ChatMessageResponse)
    await ai_social.drain_tasks()
    history = clubs.chat_history(game, game.player(c.public_id))
    user_msgs = [m for m in history if m.message_type == pb.USER_CHAT_MESSAGE]
    assert [m.player_id for m in user_msgs] == [c.public_id]
    await c.ws.close()


async def test_rate_limits_and_task_cap_prevent_spam(client, server, monkeypatch):
    """Club reply cooldown, sliding-window message cap, and MAX_PENDING_TASKS guard keep AI chat quiet and light."""
    game = _game(server)
    created = await client.call("create_club", pb.CreateClubRequest(
        name="Calm Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id
    await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    await ai_social.drain_tasks()

    ai_social.reset_runtime_state()
    monkeypatch.setattr(ai_social, "CLUB_REPLY_COOLDOWN_S", 60.0)
    monkeypatch.setattr(ai_social, "SECOND_REPLY_CHANCE", 0.0)

    before = len([m for m in clubs.chat_history(game, game.player(client.public_id))
                  if m.message_type == pb.USER_CHAT_MESSAGE and m.player_id != client.public_id])
    for i in range(4):
        await client.call("send_message", pb.ChatMessage(message=f"hi {i}", channel_type=pb.CLUB_CHANNEL),
                          pb.ChatMessageResponse)
    await ai_social.drain_tasks()
    after = len([m for m in clubs.chat_history(game, game.player(client.public_id))
                 if m.message_type == pb.USER_CHAT_MESSAGE and m.player_id != client.public_id])
    assert after - before == 1

    monkeypatch.setattr(ai_social, "CLUB_REPLY_COOLDOWN_S", 0.0)
    monkeypatch.setattr(ai_social, "CLUB_MAX_MSGS_PER_WINDOW", 1)
    await client.call("send_message", pb.ChatMessage(message="hello again?", channel_type=pb.CLUB_CHANNEL),
                      pb.ChatMessageResponse)
    await ai_social.drain_tasks()
    after_cap = len([m for m in clubs.chat_history(game, game.player(client.public_id))
                     if m.message_type == pb.USER_CHAT_MESSAGE and m.player_id != client.public_id])
    assert after_cap == after

    monkeypatch.setattr(ai_social, "MAX_PENDING_TASKS", 0)

    async def _noop() -> None:
        return None

    assert ai_social._spawn(_noop()) is False


async def test_club_can_fill_all_the_way_to_max_roster(client, server, monkeypatch):
    """Over time a player's club recruits up to MAX_ROSTER (50), transferring non-leader AI from pure-AI clubs
    if free agents run short, without ever generating extra AI players."""
    game = _game(server)
    base_now = clubs.now_s()
    monkeypatch.setattr(clubs, "now_s", lambda: base_now)

    created = await client.call("create_club", pb.CreateClubRequest(
        name="Full House Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id
    got = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    for e in [x for x in got.club.roster if x.player.id != client.public_id][:2]:
        await client.call("kick_club_member", pb.KickClubMemberRequest(player_id=e.player.id),
                          pb.KickClubMemberResponse)

    t = base_now
    for _ in range(15):
        t += clubs.AI_RECRUIT_INTERVAL_S * 5
        monkeypatch.setattr(clubs, "now_s", lambda t=t: t)
        got = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
        if len(got.club.roster) >= clubs.MAX_ROSTER:
            break
    assert len(got.club.roster) == clubs.MAX_ROSTER


async def test_transfer_respects_source_club_10_member_floor_within_single_wave(client, server, monkeypatch):
    """Even within a 5-member transfer wave, an 11-member pure-AI source club gives at most 1 member and
    never drops below AI_SOURCE_CLUB_MIN_MEMBERS (10)."""
    game = _game(server)
    base_now = clubs.now_s()
    monkeypatch.setattr(clubs, "now_s", lambda: base_now)

    created = await client.call("create_club", pb.CreateClubRequest(
        name="Quota Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id

    ai_clubs = [c for c in clubs.all_club_ids(game) if c != cid and not clubs.has_humans(game, c)]
    donor_cid = ai_clubs[0]
    for other_cid in ai_clubs:
        keep = clubs.AI_SOURCE_CLUB_MIN_MEMBERS + (1 if other_cid == donor_cid else 0)
        ms = clubs.club_members(game, other_cid)
        removable = [m for m in ms if m.role == pb.MEMBER_ROLE] + [m for m in ms if m.role == pb.CO_LEADER_ROLE]
        for m in removable[:max(0, len(ms) - keep)]:
            clubs._remove_member(game, m.public_id)
    clubs.kv_put_json(game, cid, clubs.AI_KICKED_KEY, clubs.free_agent_ids(game))

    assert len(clubs.club_members(game, donor_cid)) == clubs.AI_SOURCE_CLUB_MIN_MEMBERS + 1

    clubs.kv_put_json(game, cid, "ai_recruit_at", base_now - clubs.AI_RECRUIT_INTERVAL_S * 5)
    got = await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    assert len(got.club.roster) == 2
    assert len(clubs.club_members(game, donor_cid)) == clubs.AI_SOURCE_CLUB_MIN_MEMBERS


async def test_no_chat_flood_on_batch_recruits_or_long_silence(client, server, monkeypatch):
    """Batch AI recruitment announces at most one join line per wave, and ambient chat stops once the last
    AMBIENT_MAX_CONSECUTIVE_AI user lines are already from AI."""
    game = _game(server)
    base_now = clubs.now_s()
    monkeypatch.setattr(clubs, "now_s", lambda: base_now)

    created = await client.call("create_club", pb.CreateClubRequest(
        name="Anti Flood Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    cid = created.club.id
    await client.call("get_club", pb.ClubRequest(id=cid), pb.ClubResponse)
    await ai_social.drain_tasks()

    history = clubs.chat_history(game, game.player(client.public_id))
    sys_joins = [m for m in history if m.message_type == pb.SYSTEM_CHAT_MESSAGE]
    ai_lines = [m for m in history if m.message_type == pb.USER_CHAT_MESSAGE]
    assert len(sys_joins) == 1
    assert len(ai_lines) == 1

    t = base_now
    for _ in range(5):
        t += ai_social.AMBIENT_GAP_S + 3600
        monkeypatch.setattr(clubs, "now_s", lambda t=t: t)
        ai_social.maybe_ambient_chat(game, clubs.load_club(game, cid), t)
    ai_after = [m for m in clubs.chat_history(game, game.player(client.public_id))
                if m.message_type == pb.USER_CHAT_MESSAGE]
    assert len(ai_after) == ai_social.AMBIENT_MAX_CONSECUTIVE_AI


async def test_greeting_plus_topic_prioritizes_topic(server):
    """A greeting combined with a gameplay topic or hero mention resolves to that topic, not `greeting`."""
    game = _game(server)
    cases = [
        ("Hey everyone ready for raid", "raid"),
        ("Hi team, how is conquest looking?", "conquest"),
        ("Hello, can anyone donate gear?", "donation"),
        ("Morning! What is the best squad to build?", "team_advice"),
        ("Hey all, I just pulled a lucky pack!", "gacha"),
        ("Hey everyone!", "greeting"),
        ("Hi, thanks a lot!", "thanks"),
    ]
    for msg, expected in cases:
        intent, _, _ = ai_social.detect_intent(game, msg)
        assert intent == expected, f"{msg!r} -> {intent!r}, expected {expected!r}"

    _, lookup = ai_social._unit_names(game)
    hero_name = next(display for _, _, display in lookup if len(display) >= 4)
    intent, uid, found = ai_social.detect_intent(game, f"Hey everyone, what do you think of {hero_name}?")
    assert intent == "hero_talk" and uid > 0 and found == hero_name


async def test_ai_chat_messages_carry_varied_valid_avatar_pins(client, server):
    """Generated AI players have varied valid pin avatars (not all DEFAULT_AVATAR) and carry them in chat."""
    game = _game(server)
    items = game.gamedata.by_id("inventoryItem")
    created = await client.call("create_club", pb.CreateClubRequest(
        name="Avatar Club", settings=pb.ClubSettings(invite_policy=pb.OPEN_INVITE_POLICY)),
        pb.CreateClubResponse)
    got = await client.call("get_club", pb.ClubRequest(id=created.club.id), pb.ClubResponse)
    await ai_social.drain_tasks()

    ai_members = [e.player for e in got.club.roster if e.player.id != client.public_id]
    assert ai_members
    for m in ai_members:
        it = items.get(m.avatar_id, {})
        assert it.get("type") in ("LIMITED_PIN", "ACHIEVEMENT_PIN") and it.get("icon")
    assert any(m.avatar_id != DEFAULT_AVATAR for m in ai_members)

    history = clubs.chat_history(game, game.player(client.public_id))
    ai_msg = next(m for m in history if m.message_type == pb.USER_CHAT_MESSAGE and m.player_id != client.public_id)
    assert ai_msg.avatar_id in {m.avatar_id for m in ai_members} and ai_msg.avatar_id != 0


async def test_legacy_population_without_avatars_gets_stable_non_default_chat_avatars(
        aiohttp_client, settings, tmp_path):
    """An existing database whose generated players lack avatarId (or have DEFAULT_AVATAR) gets deterministic
    non-default pin avatars on load; AI chat messages carry them and they stay identical across reloads."""
    gd = Gamedata.shared(settings.gamedata_json)
    db_path = tmp_path / "legacy_avatars.sqlite3"
    legacy = copy.deepcopy(population.generate(gd, 55, include_free_agents=False))
    for i, e in enumerate(legacy["players"]):
        if i % 2 == 0:
            e["player"].pop("avatarId", None)
        else:
            e["player"]["avatarId"] = str(DEFAULT_AVATAR)
    db = Database(db_path)
    db.conn.execute("CREATE TABLE IF NOT EXISTS population (seed INTEGER NOT NULL, doc BLOB NOT NULL)")
    db.conn.execute("INSERT INTO population(seed, doc) VALUES (?, ?)", (55, population._blob(legacy)))
    db.conn.commit()
    db.close()

    srv1 = await aiohttp_client(create_app(dataclasses.replace(settings, db_path=db_path, population_seed=55)))
    game1 = srv1.app[GAME]
    c = await GameClient(srv1, "legacy-av-" + uuid.uuid4().hex).login()
    gen_club_id = population.clubs()[0]["id"]
    await c.call("invite_to_club", pb.ClubInviteRequest(club_id=gen_club_id, player_id=c.public_id),
                 pb.ClubInviteResponse)
    await ai_social.drain_tasks()
    ai_ids = {m.public_id for m in clubs.club_members(game1, gen_club_id) if m.public_id != c.public_id}
    ai_social.reset_runtime_state()
    await c.call("send_message", pb.ChatMessage(message="Hey everyone ready for raid",
                                                channel_type=pb.CLUB_CHANNEL), pb.ChatMessageResponse)
    reply = await _read_ai_chat_push(c, ai_ids)
    assert reply.avatar_id != 0 and reply.avatar_id != DEFAULT_AVATAR
    first_avatar = reply.avatar_id
    responder_id = reply.player_id
    await c.ws.close()

    srv2 = await aiohttp_client(create_app(dataclasses.replace(settings, db_path=db_path, population_seed=55)))
    game2 = srv2.app[GAME]
    reloaded = clubs.member_player(game2, responder_id)
    assert reloaded is not None and reloaded.avatar_id == first_avatar
