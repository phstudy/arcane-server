"""Settings > EMAIL: the PIN service (email_connect.py) as the client's SDK and the web client call it, the PIN mail
by SMTP (a local SMTP stub, no network) and by inbox, the sign-up gift, the monthly bonus, the settings check; that
no address is kept; and the feature switched off (Toggles.email_connect, the default). Time is pinned
(time_machine), never waited for."""

from __future__ import annotations

import dataclasses
import socket
import uuid
from datetime import datetime
from email import message_from_bytes
from email.policy import default as default_policy

import pytest
import time_machine
from aiosmtpd.controller import Controller
from aiosmtpd.smtp import AuthResult, LoginPassword

from arcane_server import attempts, email_connect, email_i18n
from arcane_server.config import email_problems, load_settings
from arcane_server.handlers.flash_gifts import PACIFIC
from arcane_server.proto import serverproto_pb2 as pb

T0 = datetime(2026, 1, 15, 12, 0, tzinfo=PACIFIC).timestamp()  # every test runs at this instant
BASE = "/gevs/v1/verifications"


class Inbox:
    """aiosmtpd handler: keeps every message it is handed."""

    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(message_from_bytes(envelope.original_content, policy=default_policy))
        return "250 OK"


class Login:
    def __init__(self, user, password):
        self.user, self.password = user, password
        self.seen = []

    def __call__(self, server, session, envelope, mechanism, auth_data):
        ok = isinstance(auth_data, LoginPassword) and (auth_data.login.decode(), auth_data.password.decode()) == (
            self.user, self.password)
        self.seen.append(ok)
        return AuthResult(success=ok)


@pytest.fixture
def settings(settings):
    """The feature on (Toggles.email_connect: off by default); test_off_* use `off_settings`."""
    return dataclasses.replace(settings, toggles=dataclasses.replace(settings.toggles, email_connect=True))


@pytest.fixture
def smtp():
    """A local SMTP server (loopback, own thread) taking a login without TLS."""
    inbox, login = Inbox(), Login("game", "s3cret pass ")
    with socket.socket() as sock:  # a free loopback port (the controller's own start check needs a real one)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    c = Controller(inbox, hostname="127.0.0.1", port=port, authenticator=login, auth_require_tls=False)
    c.start()
    inbox.port, inbox.login = port, login
    yield inbox
    c.stop()


@pytest.fixture
def frozen():
    with time_machine.travel(T0, tick=False) as t:
        yield t


@pytest.fixture
def smtp_settings(settings, smtp):
    return dataclasses.replace(settings, email_delivery="smtp", smtp_host="127.0.0.1", smtp_port=smtp.port,
                               smtp_user="game", smtp_password="s3cret pass ", smtp_from="Arena <pin@example.test>",
                               smtp_starttls=False)


@pytest.fixture
async def smtp_client(aiohttp_client, smtp_settings, frozen):
    from conftest import GameClient

    from arcane_server.app import create_app

    server = await aiohttp_client(create_app(smtp_settings))
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    yield c
    await c.ws.close()


@pytest.fixture
async def inbox_client(frozen, client):
    yield client


def address() -> str:
    return f"p{uuid.uuid4().hex[:10]}@example.test"


async def request(c, addr: str, player: str | None = None):
    r = await c.http.post(f"{BASE}/request/app/{player or c.public_id}/email", params={"address": addr})
    return r.status, await r.json()


async def verify(c, addr: str, pin: str):
    r = await c.http.post(f"{BASE}/verify/app/{c.public_id}/email", params={"address": addr},
                          json={"verificationPin": pin, "rewardEnv": "x"})
    return r.status, await r.json()


async def state(c):
    r = await c.http.get(f"{BASE}/status/app/{c.public_id}")
    assert r.status == 200
    return await r.json()


async def inbox(c):
    return (await c.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)).messages


def pin_of(text: str) -> str:
    import re

    return re.search(r"\b(\d{6})\b", text).group(1)


async def test_smtp_pin_verify_and_signup_gift(smtp_client, smtp):
    c, addr = smtp_client, address()
    assert await state(c) == []
    assert await request(c, addr) == (200, {"state": "REQUESTED"})
    assert smtp.login.seen == [True]
    (mail,) = smtp.messages
    assert mail["To"] == addr and mail["From"] == "Arena <pin@example.test>"
    pin = pin_of(mail["Subject"])
    body = mail.get_content()
    assert pin in body and "SETTINGS > EMAIL > ALREADY HAVE A PIN?" in body and "30 minutes" in body
    assert await verify(c, addr, "000000" if pin != "000000" else "111111") == (401, {"error": "incorrect PIN"})
    assert await verify(c, addr.upper(), pin) == (200, {"state": "VERIFIED"})
    assert await state(c) == [{"state": "VERIFIED"}]  # the state only: the address is not kept
    gifts = [m for m in await inbox(c) if m.id == email_connect.REWARD_MAIL_ID]
    assert len(gifts) == 1 and gifts[0].subject_key == "INBOX_MESSAGE_EMAIL_CONNECT_SUBJECT"
    assert gifts[0].sender_key == "INBOX_MESSAGE_EMAIL_CONNECT_SENDER"
    assert [(a.id, a.count) for a in gifts[0].attachments] == [(8689784361957873, 1)]
    # UPDATE EMAIL: a new address, verified again: the address changes, no second gift
    addr2 = address()
    assert (await request(c, addr2))[0] == 200
    assert await verify(c, addr2, pin_of(smtp.messages[-1]["Subject"])) == (200, {"state": "VERIFIED"})
    assert await state(c) == [{"state": "VERIFIED"}]
    assert len([m for m in await inbox(c) if m.id == email_connect.REWARD_MAIL_ID]) == 1


async def test_pin_in_the_players_language(smtp_client, smtp):
    from arcane_server.app import GAME

    c = smtp_client
    game = c.http.app[GAME]
    game.db.update_session(c.public_id, "ChineseTraditional", "Asia/Taipei")
    await request(c, address())
    mail = smtp.messages[-1]
    assert mail["Subject"].startswith("電子郵件驗證 PIN 碼：")
    labels = email_connect._labels(game, "ChineseTraditional")
    assert f"「{labels['settings']} > {labels['email_button']} > {labels['have_pin']}」" in mail.get_content()
    assert labels["email_button"] == "電子郵件"


async def test_resend_replaces_the_pin_and_expiry(smtp_client, smtp, frozen):
    c, addr = smtp_client, address()
    await request(c, addr)
    first = pin_of(smtp.messages[-1]["Subject"])
    await request(c, addr)  # RESEND PIN
    second = pin_of(smtp.messages[-1]["Subject"])
    if first != second:
        assert (await verify(c, addr, first))[0] == 401
    assert (await verify(c, address(), second))[0] == 401  # another address than the PIN's
    frozen.shift(email_connect.PIN_TTL_S)
    assert await verify(c, addr, second) == (410, {"error": "expired PIN"})


async def test_rate_limits(smtp_client, smtp, frozen):
    c, addr = smtp_client, address()
    for _ in range(email_connect.SENDS.max_failures):
        assert (await request(c, addr))[0] == 200
    assert (await request(c, addr))[0] == 429
    assert (await request(c, address()))[0] == 429  # per player too
    sent = len(smtp.messages)
    assert sent == email_connect.SENDS.max_failures
    frozen.shift(email_connect.SENDS.window_s)
    assert (await request(c, addr))[0] == 200
    # wrong PINs: blocked for a while, even the right one
    pin = pin_of(smtp.messages[-1]["Subject"])
    wrong = "123456" if pin != "123456" else "654321"
    for _ in range(attempts.MAX_FAILURES):
        assert (await verify(c, addr, wrong))[0] == 401
    assert (await verify(c, addr, pin))[0] == 401
    frozen.shift(attempts.WINDOW_S)
    assert (await verify(c, addr, pin))[0] == 200  # unblocked, and its 30 minutes are not over


async def test_refusals(smtp_client, smtp):
    c = smtp_client
    assert (await request(c, "not-an-address"))[0] == 400
    assert (await request(c, "a@b"))[0] == 400
    assert (await request(c, address(), player="nobody"))[0] == 404
    assert (await verify(c, address(), "123456"))[0] == 401  # never requested
    r = await c.http.post(f"{BASE}/verify/app/{c.public_id}/email", params={"address": address()}, data=b"{")
    assert r.status == 400
    assert not smtp.messages


async def test_not_connected_player_is_refused(smtp_client, smtp):
    c = smtp_client
    await c.ws.close()
    for _ in range(100):  # the server notices the closed socket on its next read
        from arcane_server.app import GAME

        if not c.http.app[GAME].is_online(c.public_id):
            break
        import asyncio

        await asyncio.sleep(0)
    assert (await request(c, address()))[0] == 403


async def test_smtp_failure_is_502_and_keeps_no_pin(smtp_client, smtp):
    from arcane_server.app import GAME

    c = smtp_client
    game = c.http.app[GAME]
    object.__setattr__(game.settings, "smtp_password", "wrong")  # the stub refuses the login
    addr = address()
    assert (await request(c, addr))[0] == 502
    assert email_connect.record(game, c.public_id) is None


async def test_inbox_delivery_and_monthly_bonus(inbox_client, frozen):
    from arcane_server.app import GAME

    c, addr = inbox_client, address()
    game = c.http.app[GAME]
    assert game.settings.email_delivery == "inbox"
    object.__setattr__(game.settings.toggles, "inbox_reward_mail_only", True)  # the PIN mail shows anyway
    try:
        assert (await request(c, addr))[0] == 200
        (mail,) = [m for m in await inbox(c) if m.id.startswith(email_connect.PIN_MAIL_ID)]
        assert (mail.subject_key, mail.body_key) == ("EMAIL_CONNECT_VERIFY_PIN", email_connect.TEXT_KEY)
        (text,) = mail.additional_parameters
        assert "<b>" in text and "SETTINGS > EMAIL > ALREADY HAVE A PIN?" in text
        assert not [m for m in await inbox(c) if m.id.startswith(email_connect.BONUS_MAIL_ID)]  # not verified yet
        assert (await verify(c, addr, pin_of(text)))[0] == 200
    finally:
        object.__setattr__(game.settings.toggles, "inbox_reward_mail_only", False)
    bonus = [m for m in await inbox(c) if m.id.startswith(email_connect.BONUS_MAIL_ID)]
    assert [m.id for m in bonus] == [email_connect.BONUS_MAIL_ID + "2026-01"]
    assert bonus[0].subject_key == "EVENT_202011_SC_MONTHLY_EMAIL_INBOX_SUBJECT" and len(bonus[0].attachments) == 1
    assert len([m for m in await inbox(c) if m.id.startswith(email_connect.BONUS_MAIL_ID)]) == 1  # once a month
    frozen.move_to(datetime(2026, 2, 1, 0, 1, tzinfo=PACIFIC))
    ids = sorted(m.id for m in await inbox(c) if m.id.startswith(email_connect.BONUS_MAIL_ID))
    assert ids == [email_connect.BONUS_MAIL_ID + "2026-02"]  # January's left the inbox at the month's end


def test_bonus_month_rolls_over_the_year():
    mid, gift, expires = email_connect.bonus_due(int(datetime(2026, 12, 31, 23, 0, tzinfo=PACIFIC).timestamp()))
    assert mid.endswith("2026-12") and expires == int(datetime(2027, 1, 1, tzinfo=PACIFIC).timestamp())


def test_text_table_is_complete():
    assert email_i18n.problems() == []
    broken = {**email_i18n.MESSAGES, "subject": {**email_i18n.MESSAGES["subject"], "fr": "PIN"}}
    old = email_i18n.MESSAGES
    email_i18n.MESSAGES = broken
    try:
        assert any("subject [fr]" in p for p in email_i18n.problems())
    finally:
        email_i18n.MESSAGES = old


def test_email_settings_problems(monkeypatch):
    for k in ("ARCANE_EMAIL_DELIVERY", "ARCANE_SMTP_HOST", "ARCANE_SMTP_PORT", "ARCANE_SMTP_USER", "ARCANE_SMTP_PASSWORD",
              "ARCANE_SMTP_FROM", "ARCANE_SMTP_STARTTLS"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings()
    assert (s.email_delivery, email_problems(s)) == ("inbox", [])
    monkeypatch.setenv("ARCANE_SMTP_HOST", "smtp.example.test")
    s = load_settings()
    assert s.email_delivery == "smtp"
    (p,) = email_problems(s)
    assert "ARCANE_SMTP_FROM" in p and "ARCANE_SMTP_HOST" in p  # names what to set
    monkeypatch.setenv("ARCANE_SMTP_FROM", "pin@example.test")
    monkeypatch.setenv("ARCANE_SMTP_USER", "u")
    assert any("ARCANE_SMTP_PASSWORD" in p for p in email_problems(load_settings()))
    monkeypatch.setenv("ARCANE_SMTP_PASSWORD", "pw")
    s = load_settings()
    assert email_problems(s) == [] and (s.smtp_port, s.smtp_starttls) == (587, True)
    assert "pw" not in repr(s)  # the password never reaches a log line
    monkeypatch.setenv("ARCANE_EMAIL_DELIVERY", "inbox")
    assert any("ARCANE_EMAIL_DELIVERY=inbox" in p for p in email_problems(load_settings()))
    monkeypatch.setenv("ARCANE_EMAIL_DELIVERY", "pigeon")
    assert any("smtp, inbox" in p for p in email_problems(load_settings()))
    monkeypatch.setenv("ARCANE_EMAIL_DELIVERY", "smtp")
    monkeypatch.setenv("ARCANE_SMTP_PORT", "abc")
    assert any("ARCANE_SMTP_PORT" in p for p in email_problems(load_settings()))


def test_startup_refuses_incomplete_smtp(settings):
    from arcane_server.app import create_app
    from arcane_server.content import ContentError

    bad = dataclasses.replace(settings, email_delivery="smtp", smtp_host="smtp.example.test")
    with pytest.raises(ContentError, match="ARCANE_SMTP_FROM"):
        create_app(bad)


async def test_admin_shows_only_that_an_email_was_verified(inbox_client):
    from arcane_server.admin.api import _player_detail
    from arcane_server.admin.core import init_audit
    from arcane_server.app import GAME

    c, addr = inbox_client, address()
    game = c.http.app[GAME]
    init_audit(game.db.conn)  # (the admin UI's table: the admin is off in tests)
    assert _player_detail(game, c.public_id)["email_verified"] is False
    await request(c, addr)
    (mail,) = [m for m in await inbox(c) if m.id.startswith(email_connect.PIN_MAIL_ID)]
    await verify(c, addr, pin_of(mail.additional_parameters[0]))
    detail = _player_detail(game, c.public_id)
    assert detail["email_verified"] is True and addr not in repr(detail)


def _stored_text(game) -> str:
    """Every value of every table in the game's database, as text (WAL included: the connection reads it)."""
    conn = game.db.conn
    out = []
    for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        for row in conn.execute(f'SELECT * FROM "{table}"'):
            out.append(repr(row))
    return "\n".join(out)


async def test_no_address_is_stored_or_logged(smtp_client, smtp, caplog):
    from arcane_server.app import GAME

    c, addr = smtp_client, address()
    game = c.http.app[GAME]
    with caplog.at_level("DEBUG"):
        await request(c, addr)
        assert addr.split("@")[0] not in _stored_text(game)  # only a hash of (player, address, PIN) until used
        assert await verify(c, addr, pin_of(smtp.messages[-1]["Subject"])) == (200, {"state": "VERIFIED"})
    stored = _stored_text(game)
    assert addr.split("@")[0] not in stored and addr.upper().split("@")[0] not in stored
    assert email_connect.record(game, c.public_id).pin_hash == ""  # gone once used
    # the server's own log lines (production runs without aiohttp's access log, which would print the query:
    # __main__ access_log=None; app.access_log prints the path only)
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("arcane_server"))
    assert "email PIN for" in ours and addr.split("@")[0] not in ours
    assert {r[1] for r in game.db.conn.execute("PRAGMA table_info(email_connect)")} == {
        "public_id", "verified_at", "rewarded", "pin_hash", "pin_expires"}


def test_a_first_version_table_loses_its_addresses(tmp_path):
    """The first version kept the verified and the pending address: opening it rebuilds the table without them,
    keeping who verified (and got the gift)."""
    import sqlite3

    from arcane_server import email_connect as ec

    conn = sqlite3.connect(tmp_path / "old.sqlite3")
    conn.executescript(
        "CREATE TABLE email_connect (public_id TEXT PRIMARY KEY, email TEXT NOT NULL DEFAULT '', verified_at INTEGER "
        "NOT NULL DEFAULT 0, rewarded INTEGER NOT NULL DEFAULT 0, pending_email TEXT NOT NULL DEFAULT '', pin_hash "
        "TEXT NOT NULL DEFAULT '', pin_expires INTEGER NOT NULL DEFAULT 0);"
        "INSERT INTO email_connect VALUES ('A', 'a@example.test', 100, 1, '', '', 0);"
        "INSERT INTO email_connect VALUES ('B', '', 0, 0, 'b@example.test', 'h', 999);")

    class Db:
        pass

    class G:
        db = Db()

    G.db.conn = conn
    ec._READY.pop(id(conn), None)
    assert ec.record(G, "A") == ec.Record(100, True, "", 0)
    assert ec.record(G, "B") == ec.Record(0, False, "", 0)
    rows = repr(conn.execute("SELECT * FROM email_connect").fetchall())
    assert "example.test" not in rows


@pytest.fixture
async def off_client(aiohttp_client, frozen, tmp_path):
    """A server with the default settings: Settings > EMAIL off."""
    from conftest import GameClient, require_client_data

    from arcane_server.app import create_app

    require_client_data()  # the server loads the content set (the `settings` fixture's skip, without its settings)
    base = load_settings()
    assert base.toggles.email_connect is False  # the default, every profile
    assert load_settings().toggles.email_connect is False
    s = dataclasses.replace(base, db_path=tmp_path / "off.sqlite3", seed_player=None, game_epoch=None,
                            toggles=dataclasses.replace(base.toggles, skip_tutorial=True, population_growth="off"))
    server = await aiohttp_client(create_app(s))
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    yield c
    await c.ws.close()


async def test_off_hides_the_button_refuses_and_stores_nothing(off_client):
    from arcane_server.app import GAME
    from arcane_server.game import EMAIL_CONNECT_FEATURE, lockable_feature_ids

    c, addr = off_client, address()
    game = c.http.app[GAME]
    feature = lockable_feature_ids()[EMAIL_CONNECT_FEATURE]
    # the client hides the EMAIL button while EMAIL_CONNECT is locked (onboarded players have every other feature)
    assert feature not in game.player(c.public_id).unlocked_features
    for status, body in (await request(c, addr), await verify(c, addr, "123456")):
        assert (status, body) == (404, {"error": "email connect is off"})
    r = await c.http.get(f"{BASE}/status/app/{c.public_id}")
    assert r.status == 404
    assert not [m for m in await inbox(c) if m.id.startswith("email_connect:")]  # no PIN, no bonus
    assert email_connect.record(game, c.public_id) is None


async def test_off_takes_the_feature_off_a_stored_player(off_client):
    from arcane_server.app import GAME
    from arcane_server.game import EMAIL_CONNECT_FEATURE, lockable_feature_ids, normalize_player

    game = off_client.http.app[GAME]
    feature = lockable_feature_ids()[EMAIL_CONNECT_FEATURE]
    p = pb.Player()
    p.CopyFrom(game.player(off_client.public_id))
    p.unlocked_features.append(feature)  # unlocked while the feature was on (or in an imported account)
    normalize_player(game.gamedata, p, int(T0))
    assert feature not in p.unlocked_features


@pytest.mark.parametrize("profile", ["single", "multiplayer"])
def test_off_by_default_in_every_profile(profile, monkeypatch):
    from arcane_server.config import load_toggles

    monkeypatch.delenv("ARCANE_EMAIL_CONNECT", raising=False)
    assert load_toggles(profile).email_connect is False
    assert load_toggles(profile, {"ARCANE_EMAIL_CONNECT": "on"}).email_connect is True
