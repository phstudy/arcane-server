"""Settings > EMAIL (email connect): verify an email address with a PIN, a sign-up gift, a monthly bonus gift.

The client's flow (Settings > EMAIL): the
player types an address and taps SEND; the client asks its SDK's email verification service for a PIN (the SDK
answers REQUESTED at once, whatever happens to the mail), the player types the PIN and taps ENTER; the SDK posts it to
the service, which answers VERIFIED, or HTTP 401 (INCORRECT_PIN) / 410 (EXPIRED_PIN); the client tells the game
server the state (set_last_known_email_connect_state) and, on the first verification, says the gift is in the inbox.
The settings button and the popup ask the service for the state first (VERIFIED or not).

The original's service and the PIN mail were the publisher's; this server is the service now (HTTP, below), on the
paths the SDK uses, plus one of its own for the PIN request (the SDK sent that as a marketing event: patch_apk sends
it here). The web client calls the same paths.

Off by default (Toggles.email_connect, ARCANE_EMAIL_CONNECT=on to offer it): the server collects no email addresses.
Off, the lockable feature EMAIL_CONNECT never unlocks (game.withheld_features), so the client hides the EMAIL button
as it does for a locked feature; every path below answers 404 {"error": "email connect is off"} (the SDK maps a
non-2xx answer to INVALID at once); no PIN, sign-up gift or monthly bonus mail.
On, no address is kept: the PIN is stored only as a hash of (player, address, PIN) until it is used or replaced, the
account keeps only that it verified one (verified_at), the per-address rate limit counts a salted hash of the
address in memory, logs name the player only. The status answer carries the state only: the SDK reads nothing else
(any element whose "state" is VERIFIED / AWARDED).

- POST /gevs/v1/verifications/request/{app}/{player}/email?address=A -> 200 {"state": "REQUESTED"}; 400 bad
  address, 404 unknown player, 403 player not connected, 429 too many PINs lately, 502 mail not sent.
- POST /gevs/v1/verifications/verify/{app}/{player}/email?address=A, body {"verificationPin": P}
  -> 200 {"state": "VERIFIED"}; 401 wrong PIN (also: no PIN for that address, too many wrong PINs lately),
  410 expired PIN, 400 / 403 / 404 as above.
- GET|POST /gevs/v1/verifications/status/{app}/{player} -> 200 [{"state": "VERIFIED"}] or [].
{player} is Player.id (the SDK's user id); {app} is not checked.

The PIN (6 digits, PIN_TTL_S, real time: an infrastructure TTL) goes out as the settings say (Settings.email_delivery):
"smtp" a real email (mailer.py), "inbox" an in-game inbox message (no network: the offline build). Its text is
email_i18n's, in the player's language. A new request replaces the PIN (RESEND PIN, CHANGE EMAIL). Requests are rate
limited per player and per address (SENDS, the address as a salted hash), wrong PINs per player (attempts.THROTTLE);
both real time, in memory.

On the first verification of an account the sign-up gift arrives by inbox (INBOX_MESSAGE_EMAIL_CONNECT_*, the
client's "check your inbox soon for your sign up rewards"): constants.emailConnectLifetimeReward, the item whose
count tells the client the player signed up before (GUESS: only that item; the original's EmailConnectCampaigns
gamedata is not in the v29 set). A later verification (UPDATE EMAIL) sends nothing again. Every game month a
verified player gets the "Summoners' Council - Bonus Free Gift" mail (EVENT_202011_SC_MONTHLY_EMAIL_INBOX_*; GUESS:
one flash gift, in turn; no source gives its contents, and there is no Council membership here: every verified
player gets it).

Table email_connect(public_id PK, verified_at, rewarded, pin_hash, pin_expires): times real. A table of the first
version (with the addresses, columns email / pending_email) is rebuilt without them when the server opens it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from aiohttp import web

from arcane_server import attempts, clock, email_i18n, loc_text, mailer
from arcane_server.handlers import feature_mail, inbox_store
from arcane_server.handlers.flash_gifts import GIFTS, PACIFIC

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.rpc import Session

log = logging.getLogger(__name__)

PIN_DIGITS = 6  # the client's ENTER needs more than 5 digits (EmailConnectView.PinInputValueChanged)
PIN_TTL_S = 30 * 60  # real seconds a PIN stays valid (ours: the original's TTL is not in the client)
SENDS = attempts.Throttle(max_failures=5, window_s=60 * 60)  # PIN requests per player and per address an hour
MAX_ADDRESS = 254

REWARD_MAIL = feature_mail.pair("INBOX_MESSAGE_EMAIL_CONNECT")
SENDER = "INBOX_MESSAGE_EMAIL_CONNECT_SENDER"
BONUS_MAIL = feature_mail.pair("EVENT_202011_SC_MONTHLY_EMAIL_INBOX")
PIN_SUBJECT = "EMAIL_CONNECT_VERIFY_PIN"  # "PIN SENT"
TEXT_KEY = "LC_RANK"  # a client text that is just "{0}": the PIN mail's body is our own text (email_i18n)
REWARD_TTL_S = 30 * 86400  # game seconds the sign-up gift waits in the inbox (ours)
PIN_MAIL_ID, REWARD_MAIL_ID, BONUS_MAIL_ID = "email_connect:pin:", "email_connect:signup", "email_connect:bonus:"

_ADDRESS = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s.]+")
_COLUMNS = ("public_id TEXT PRIMARY KEY, verified_at INTEGER NOT NULL DEFAULT 0, rewarded INTEGER NOT NULL DEFAULT 0, "
            "pin_hash TEXT NOT NULL DEFAULT '', pin_expires INTEGER NOT NULL DEFAULT 0")
_SCHEMA = f"CREATE TABLE IF NOT EXISTS email_connect ({_COLUMNS});"
_ADDRESS_SALT = secrets.token_bytes(16)  # the per-address rate limit's key (in memory, this process only)
_READY: dict[int, sqlite3.Connection] = {}


class Refused(Exception):
    """A request the service answers with an HTTP error (`status`), `reason` for the log / response."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


@dataclass(frozen=True)
class Record:
    verified_at: int
    rewarded: bool
    pin_hash: str
    pin_expires: int


def _conn(game: Game) -> sqlite3.Connection:
    conn = game.db.conn
    if _READY.get(id(conn)) is not conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(email_connect)")}
        if "email" in cols or "pending_email" in cols:  # the first version kept the addresses: drop them
            conn.executescript(
                "ALTER TABLE email_connect RENAME TO email_connect_v1;" + _SCHEMA +
                "INSERT INTO email_connect(public_id, verified_at, rewarded, pin_hash, pin_expires) "
                "SELECT public_id, CASE WHEN email != '' THEN MAX(verified_at, 1) ELSE 0 END, rewarded, '', 0 "
                "FROM email_connect_v1; DROP TABLE email_connect_v1;")
        conn.executescript(_SCHEMA)
        _READY[id(conn)] = conn
    return conn


def record(game: Game, public_id: str) -> Record | None:
    row = _conn(game).execute(
        "SELECT verified_at, rewarded, pin_hash, pin_expires FROM email_connect WHERE public_id=?",
        (public_id,)).fetchone()
    return Record(row[0], bool(row[1]), row[2], row[3]) if row else None


def verified(game: Game, public_id: str) -> bool:
    """Whether the account verified an address (which one is not kept)."""
    r = record(game, public_id)
    return bool(r and r.verified_at)


def enabled(game: Game) -> bool:
    return game.settings.toggles.email_connect


def _address_key(address: str) -> str:
    return hmac.new(_ADDRESS_SALT, address.casefold().encode(), hashlib.sha256).hexdigest()


def valid_address(address: str) -> bool:
    """A plausible address: something@domain.tld, no spaces (the client checks only '@' followed by a '.')."""
    return len(address) <= MAX_ADDRESS and bool(_ADDRESS.fullmatch(address))


def _pin_hash(public_id: str, address: str, pin: str) -> str:
    return hashlib.sha256(f"{public_id}\n{address.casefold()}\n{pin}".encode()).hexdigest()


def _player(game: Game, public_id: str, address: str) -> None:
    """Refused unless the feature is on (Toggles.email_connect), the address is plausible and the player exists and is
    connected (only someone playing the account asks: the SDK and the web client both run inside the logged-in
    game)."""
    if not enabled(game):
        raise Refused(404, "email connect is off")
    if not valid_address(address):
        raise Refused(400, "not a valid email address")
    if game.db.account_by_public_id(public_id) is None:
        raise Refused(404, "unknown player")
    if not game.is_online(public_id):
        raise Refused(403, "player not connected")


def _labels(game: Game, language: str | None) -> dict[str, str]:
    loc = loc_text.language(game, language)
    return {name: re.sub(r"<[^>]+>", "", loc.get(key, key)) for name, key in email_i18n.LABELS.items()}


async def request_pin(game: Game, public_id: str, address: str) -> None:
    """Send a new PIN for `address` (replacing any earlier one) as the settings say; Refused when it cannot be."""
    address = address.strip()
    _player(game, public_id, address)
    if SENDS.blocked("player", public_id) or SENDS.blocked("address", _address_key(address)):
        raise Refused(429, "too many PIN requests lately")
    pin = f"{secrets.randbelow(10 ** PIN_DIGITS):0{PIN_DIGITS}d}"
    language = game.db.account_language(public_id)
    values = {"pin": pin, "minutes": str(PIN_TTL_S // 60), **_labels(game, language)}
    settings = game.settings
    if settings.email_delivery == "smtp":
        try:
            await mailer.send(settings, address, email_i18n.text("subject", language, pin=pin),
                              email_i18n.text("body", language, **values))
        except mailer.MailError as e:
            log.warning("email PIN for %s not sent: %s", public_id, e)
            raise Refused(502, "the mail could not be sent") from None
    else:
        now = clock.now()
        inbox_store.send_inbox_message(
            game, public_id, subject_key=PIN_SUBJECT, body_key=TEXT_KEY, sender_key=SENDER,
            ttl_s=PIN_TTL_S * clock.speed(), message_id=f"{PIN_MAIL_ID}{now}:{secrets.token_hex(4)}",
            additional_parameters=[email_i18n.text("inbox", language, **values)])
    SENDS.failed("player", public_id)
    SENDS.failed("address", _address_key(address))
    _conn(game).execute(
        "INSERT INTO email_connect(public_id, pin_hash, pin_expires) VALUES (?,?,?) "
        "ON CONFLICT(public_id) DO UPDATE SET pin_hash=excluded.pin_hash, pin_expires=excluded.pin_expires",
        (public_id, _pin_hash(public_id, address, pin), clock.real_now() + PIN_TTL_S))
    log.info("email PIN for %s sent by %s", public_id, settings.email_delivery)


def verify(game: Game, public_id: str, address: str, pin: str) -> str:
    """VERIFIED, or Refused 401 (wrong PIN, none for that address, too many wrong ones lately) / 410 (expired)."""
    address = address.strip()
    _player(game, public_id, address)
    if attempts.THROTTLE.blocked("email_pin", public_id):
        raise Refused(401, "too many wrong PINs lately")
    r = record(game, public_id)
    # the hash covers the address: a PIN typed for another address than the one it was sent to does not match
    if r is None or not r.pin_hash or not hmac.compare_digest(r.pin_hash, _pin_hash(public_id, address, pin.strip())):
        attempts.THROTTLE.failed("email_pin", public_id)
        raise Refused(401, "incorrect PIN")
    if clock.real_now() >= r.pin_expires:
        raise Refused(410, "expired PIN")
    _conn(game).execute(
        "UPDATE email_connect SET verified_at=?, pin_hash='', pin_expires=0, rewarded=1 WHERE public_id=?",
        (clock.real_now(), public_id))
    if not r.rewarded:
        _send_reward(game, public_id)
    log.info("email of %s verified", public_id)
    return "VERIFIED"


def _reward_item(game: Game) -> int:
    return int(game.gamedata.single("constants")["emailConnectLifetimeReward"])


def _send_reward(game: Game, public_id: str) -> None:
    inbox_store.send_inbox_message(game, public_id, subject_key=REWARD_MAIL[0], body_key=REWARD_MAIL[1],
                                   sender_key=SENDER, attachments=[(_reward_item(game), 1)], ttl_s=REWARD_TTL_S,
                                   message_id=REWARD_MAIL_ID)


def status(game: Game, public_id: str) -> list[dict[str, str]]:
    """The service's status answer: VERIFIED once an address was verified (the SDK reads only the state)."""
    return [{"state": "VERIFIED"}] if verified(game, public_id) else []


# --- the monthly bonus gift -----------------------------------------------------------------------------------------


def bonus_due(now: int) -> tuple[str, tuple[int, int], int]:
    """(message id, gift, expiry) of the bonus mail of the game month (Pacific) holding game time `now`."""
    d = datetime.fromtimestamp(now, PACIFIC)
    nxt = datetime(d.year + d.month // 12, d.month % 12 + 1, 1, tzinfo=PACIFIC)
    return f"{BONUS_MAIL_ID}{d.year:04d}-{d.month:02d}", GIFTS[(d.year * 12 + d.month) % len(GIFTS)], int(nxt.timestamp())


def deliver(session: Session) -> None:
    """inbox_store.INBOX_HOOKS: a verified player's bonus gift of this month, once (only while the feature is on)."""
    if not enabled(session.game) or not verified(session.game, session.public_id):
        return
    now = clock.now()
    mid, gift, expires = bonus_due(now)
    inbox_store.send_inbox_message(session.game, session.public_id, subject_key=BONUS_MAIL[0], body_key=BONUS_MAIL[1],
                                   attachments=[gift], ttl_s=max(1, expires - now), message_id=mid)


def _keys(game: Game) -> list[tuple[str, str, int]]:
    return [(*REWARD_MAIL, 0), (*BONUS_MAIL, 0), (PIN_SUBJECT, TEXT_KEY, 1)]


def content_problems(game: Game) -> list[str]:
    """Startup check: the PIN text table, the passthrough text key, the reward item."""
    out = email_i18n.problems()
    if (t := loc_text.english(game).get(TEXT_KEY)) != "{0}":
        out.append(f"email_connect.TEXT_KEY {TEXT_KEY} is {t!r} in English, not '{{0}}': pick a key whose text is "
                   "only {0} (the PIN mail's body is our own text)")
    try:
        if _reward_item(game) not in game.gamedata.by_id("inventoryItem"):
            out.append(f"constants.emailConnectLifetimeReward {_reward_item(game)} is not an inventory item")
    except (KeyError, TypeError, ValueError):
        out.append("gamedata constants has no emailConnectLifetimeReward")
    for name, key in email_i18n.LABELS.items():
        if key not in loc_text.english(game):
            out.append(f"email_i18n.LABELS {name}: unknown localization key {key}")
    return out


def _register() -> None:
    feature_mail.register("email_connect", None, _keys)
    inbox_store.ALWAYS_SHOWN.add(PIN_MAIL_ID)
    if deliver not in inbox_store.INBOX_HOOKS:
        inbox_store.INBOX_HOOKS.append(deliver)


_register()


# --- HTTP (the SDK's paths) -----------------------------------------------------------------------------------------


def _game(request: web.Request) -> Game:
    from arcane_server.app import GAME

    return request.app[GAME]


def _error(e: Refused) -> web.Response:
    return web.json_response({"error": e.reason}, status=e.status)


def _off() -> web.Response:
    return _error(Refused(404, "email connect is off"))


async def http_request(request: web.Request) -> web.Response:
    try:
        await request_pin(_game(request), request.match_info["player"], request.query.get("address", ""))
    except Refused as e:
        return _error(e)
    return web.json_response({"state": "REQUESTED"})


async def http_verify(request: web.Request) -> web.Response:
    if not enabled(_game(request)):
        return _off()
    try:
        body = json.loads(await request.text() or "{}")
        pin = str(body.get("verificationPin", "")) if isinstance(body, dict) else ""
    except ValueError:
        return web.json_response({"error": "body is not JSON"}, status=400)
    try:
        state = verify(_game(request), request.match_info["player"], request.query.get("address", ""), pin)
    except Refused as e:
        return _error(e)
    return web.json_response({"state": state})


async def http_status(request: web.Request) -> web.Response:
    if not enabled(_game(request)):
        return _off()
    return web.json_response(status(_game(request), request.match_info["player"]))


def setup(app: web.Application) -> None:
    base = "/gevs/v1/verifications"
    app.router.add_post(base + "/request/{app}/{player}/email", http_request)
    app.router.add_post(base + "/verify/{app}/{player}/email", http_verify)
    app.router.add_route("GET", base + "/status/{app}/{player}", http_status)
    app.router.add_route("POST", base + "/status/{app}/{player}", http_status)
