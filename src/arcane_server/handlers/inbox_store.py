"""RPC handlers: inbox, store, IAP catalog, shipments (exchanges), gem exchange, daily quests (activities).

Storage (all in the main SQLite DB, schema owned by this module, created lazily):
  inbox_message(public_id, id, sent_at, expires_at, status, message)
      one row per inbox message; `message` is a serialized pb.InboxMessage, the `status` column is
      authoritative (UNREAD/READ/CLAIMED/DELETED). Deleted rows are kept (status=DELETED) so one-off
      messages such as the welcome gift are never re-sent.
  shop_state(public_id, state)
      per-player JSON for things the Player protobuf has no field for: free-pack cooldowns, daily
      and lifetime purchase-limit counters, shipment periods + purchased slots, the last daily-quest reset day and
      the welcome-message flag.
Daily quests live in `Player.activities` (the client reads them from the player), so they are part of
the player blob; `Player.next_free_store_item_timestamp` and `Player.day_end_timestamp` are kept in sync.

Content:
  * store: the content store (content/store/store.json) plus rebuilt event chests it lacks
    (content/store/event_store.json: The Path of Peril's Onward Chest, next to the content's Toy Story Chest, and
    its packs, on sale only while that event runs) and the Passholder Chests (passholder_chests.py: by player level,
    contents from gamedata). Without real money (StoreRules, toggles
    gem_priced_real_money_packs / vip_forever / free_passport_passes): real-money packs cost their content gem
    price (else USD x GEMS_PER_USD) with their content purchase limits, gem packs are free once a week, the 2020
    limited-time offers are permanent, the VIP cards (vip.py) and the passholder passes (passport.py, rewritten for
    the current season, plus Platinum) are sold for gems; with the toggle off all of these are hidden. IAP product
    ids are stripped. Limits: day limits reset at the player's local midnight; lifetime limits are kept (once per
    account); the "occasional" limits of the now permanent packs reset daily (our choice; _DAILY_INSTEAD); a pass is
    limited by owning it; a Passholder XP pack to one per season (passport.XP_PACKS_PER_SEASON).
  * shipments/exchanges: the server content's shipment offers (content/store/shipments.json). Each shipment rotates
    every `constants.shipmentRefreshTime` seconds (6h): slots get fresh ids and all purchases reset; a paid refresh
    resets them early. Plus the exchange of the active tower event (events.tower_exchanges): listed only while the tower
    event is on, restocked TOWER_EXCHANGE_RESTOCKS times a run, tier-exclusive offers stay locked until that tier was cleared in the
    window.
  * IAP: real-money purchases cannot complete (no Google Play billing for this app any more).
    `iap_catalog` lists exactly the product ids still referenced by the served store (normally none),
    and any buy request carrying IAP purchase data is rejected with BAD_REQUEST without granting.

Hooks for other areas (import from arcane_server.handlers.inbox_store):
  * unread_inbox_count(game, public_id) -> int          (home_inbox badge)
  * send_inbox_message(game, public_id, ...) -> str     (deliver rewards by mail)
  * refresh_daily_activities(session) -> bool           (call before returning Player; True if changed)
  * record_activity(session, kind, amount=1)             (progress a daily quest, see DAILY_QUESTS kinds)
  * INBOX_HOOKS.append(fn(session))                      (deliver due mail before the inbox is listed / counted)
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
import sqlite3
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

from google.protobuf import json_format

from arcane_server import content_data, clock
from arcane_server import loot
from arcane_server import tutorial
from arcane_server import passholder_chests, store_gear, store_limits, vip
from arcane_server.handlers import arena_pack, passport
from arcane_server.config import PROJECT_ROOT
from arcane_server.unit_stats import f32
from arcane_server.clock import current_timezone, day_end, day_start, local_day
from arcane_server.unit_stats import MAX_RARITY
from arcane_server.game import is_vip as game_is_vip, vip_feature_reached
from arcane_server.inventory import PLAYER_XP_ITEM, consume_item, grant_item, item_count
from arcane_server.handlers import clubs
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import AFTER_RPC, RpcError, Session, rpc

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.gamedata import Gamedata

log = logging.getLogger(__name__)

DAY = 86400
# DateTime.MinValue as epoch seconds, wrapped to uint64: what the client expects for "no limit".
NO_LIMIT_TS = 18446744011573954816

GEMS = 31
GOLD = 13
PLAYER_XP = PLAYER_XP_ITEM  # player XP (constants.xpIds.player), not an XP potion
TRAIN_MAT = 26


def _now() -> int:
    return clock.now()


def _day_start(ts: int) -> int:
    """Start of the player's local day (see arcane_server.clock)."""
    return day_start(ts)


def _week_start(ts: int) -> int:
    """Start (Monday 00:00) of the player's local week."""
    start, _, local = local_day(ts, current_timezone())
    return day_start(start - local.weekday() * 86400 + 43200)  # (+12 h: lands inside Monday across DST)


def _week_end(ts: int) -> int:
    return _week_start(_week_start(ts) + 8 * 86400)


def _weekly(it: pb.StoreItem) -> bool:
    """The plain gem packs are free once a week (our choice); the first-time-bonus packs once ever."""
    return _is_gem_pack(it) and not is_first_time_bonus(it)


# --- storage -----------------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS inbox_message (
    public_id   TEXT NOT NULL,
    id          TEXT NOT NULL,
    sent_at     INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL,  -- 0 = never
    status      INTEGER NOT NULL,  -- pb.InboxMessageStatus
    message     BLOB NOT NULL,     -- pb.InboxMessage (its status field is ignored)
    PRIMARY KEY (public_id, id)
);
CREATE TABLE IF NOT EXISTS shop_state (
    public_id   TEXT PRIMARY KEY,
    state       TEXT NOT NULL      -- JSON, see module docstring
);
"""

_schema_ready: set[int] = set()


def _conn(game: Game) -> sqlite3.Connection:
    db = game.db
    conn = db.conn
    if id(conn) not in _schema_ready:
        conn.executescript(SCHEMA)
        _schema_ready.add(id(conn))
    return conn


def _load_state(game: Game, public_id: str) -> dict:
    row = _conn(game).execute("SELECT state FROM shop_state WHERE public_id=?", (public_id,)).fetchone()
    return json.loads(row[0]) if row else {}


def _save_state(game: Game, public_id: str, state: dict) -> None:
    _conn(game).execute(
        "INSERT INTO shop_state(public_id, state) VALUES (?,?) "
        "ON CONFLICT(public_id) DO UPDATE SET state=excluded.state",
        (public_id, json.dumps(state, sort_keys=True)),
    )


# --- inventory deltas --------------------------------------------------------------------------


def _is_vip(player: pb.Player, now: int) -> bool:
    return game_is_vip(player, now)


def _add_delta(delta: pb.InventoryDelta, item_id: int, count: int) -> None:
    for it in delta.items:
        if it.id == item_id:
            it.count += count
            return
    delta.items.add(id=item_id, count=count)


def _grant(session: Session, delta: pb.InventoryDelta, items: Iterable[tuple[int, int]], cards: bool = False) -> None:
    """Grant to the session's player; player XP through campaign.grant_xp_into (levels up, player_level_up).
    cards: a pack's draws, one delta entry each (the client deals a card and lists a summary cell per entry, never
    grouping by item); otherwise one entry per item."""
    from arcane_server.handlers.campaign import XP_ITEM, grant_xp_into  # (campaign imports this module)

    for item_id, count in items:
        if item_id == XP_ITEM and count > 0:
            grant_xp_into(session.game.gamedata, session.player, count, delta, _now())
        elif item_id and count > 0:
            grant_item(session.player, item_id, count)
            if cards:
                delta.items.add(id=item_id, count=count)
            else:
                _add_delta(delta, item_id, count)


def _pay(player: pb.Player, delta: pb.InventoryDelta, costs: Iterable[tuple[int, int]]) -> None:
    """Consume all costs or nothing (RpcError BAD_REQUEST when short)."""
    costs = [(i, c) for i, c in costs if i and c > 0]
    need: dict[int, int] = {}
    for i, c in costs:
        need[i] = need.get(i, 0) + c
    for i, c in need.items():
        if item_count(player, i) < c:
            raise RpcError(pb.BAD_REQUEST, f"not enough of item {i} (need {c}, have {item_count(player, i)})")
    for i, c in need.items():
        consume_item(player, i, c)
        _add_delta(delta, i, -c)


def _reward_items(rewards: Iterable[pb.InventoryItem], vip: bool) -> list[tuple[int, int]]:
    return [(r.id, r.count) for r in rewards if vip or not r.vip_exclusive]


# --- inbox ---------------------------------------------------------------------------------------

WELCOME_ID = "welcome"
WELCOME_ATTACHMENTS = ((GEMS, 1000), (GOLD, 50000), (PLAYER_XP, 100), (TRAIN_MAT, 1000))
WELCOME_TTL = 30 * DAY


_PLACEHOLDER = re.compile(r"\{(\d+)\}")
_TEXT_KEY = re.compile(r"[A-Z0-9]+(_[A-Za-z0-9]+)+")
# The PvP league reward mails' bodies with a {0} for the league -> the same body written out for one league.
LEAGUE_BODIES = {"PVP_PAYOUT_WEEKLY_INBOX_MSG": "PVPRANK_INBOXMESSAGE_{league}_BODY",
                 "PVP_PAYOUT_SEASON_INBOX_MSG": "PVPRANK_SEASONREWARDS_INBOXMESSAGE_{league}_BODY"}


def league_body(shared_body: str, rank_name_key: str) -> str:
    """The body key of a league reward mail for the league `rank_name_key` names (gamedata pvpRank.rankNameKey). The
    client fills a {0} with the parameter as it is, never localized, so the shared body would show the key itself;
    each league has its own body with its name written out, in every language."""
    return LEAGUE_BODIES[shared_body].format(league=rank_name_key.removeprefix("PVPRANK_").removesuffix("_NAME"))


def _name_league(m: pb.InboxMessage) -> None:
    """A league reward mail stored with the shared body and the league's name key gets its league's own body."""
    if m.body_key in LEAGUE_BODIES and len(m.additional_parameters) == 1:
        m.body_key = league_body(m.body_key, m.additional_parameters[0])
        del m.additional_parameters[:]


# body key -> the line the client appends for each group of its parameters (instead of string.Format of the body):
# the item-request mail lists its donors, one line per (name, count)
LIST_BODIES = {"CLUB_INBOX_MESSAGE_BODY_ITEM_REQUEST_FULFILLED": "CLUB_INBOX_MESSAGE_BODY2_ITEM_REQUEST_FULFILLED"}


def check_parameters(game: Game, subject_key: str, body_key: str, params: list[str], player_names: bool = False) -> None:
    """RuntimeError unless the English subject and body use exactly {0}..{len(params) - 1} (a LIST_BODIES body: its
    line's placeholders, repeated for each group of parameters), and no parameter is itself a text key, which the
    client would show raw (`player_names`: the parameters are names players chose, which may look like one)."""
    from arcane_server.handlers import events

    loc = events.catalog(game).loc
    if body_key in LIST_BODIES:
        line = {int(n) for n in _PLACEHOLDER.findall(loc.get(LIST_BODIES[body_key], ""))}
        if not params or not line or len(params) % len(line) or line != set(range(len(line))):
            raise RuntimeError(f"inbox message {body_key}: needs groups of {len(line)} parameters, given {len(params)}")
        return
    used = {int(n) for k in (subject_key, body_key) for n in _PLACEHOLDER.findall(loc.get(k, ""))}
    if used != set(range(len(params))):
        raise RuntimeError(f"inbox message {subject_key} / {body_key}: its text uses {sorted(used)}, "
                           f"given {len(params)} parameter(s)")
    if not player_names and (keys := [p for p in params if _TEXT_KEY.fullmatch(p) and p in loc]):
        raise RuntimeError(f"inbox message {subject_key} / {body_key}: parameter(s) {keys} are text keys, and the client "
                           "shows a parameter as it is: use a body that has the text written out (league_body)")


def send_inbox_message(
    game: Game,
    public_id: str,
    *,
    subject_key: str,
    body_key: str,
    sender_key: str = "INBOX_MESSAGE_SENDER_ADMIN",
    attachments: Iterable[tuple[int, int]] = (),
    ttl_s: int = 7 * DAY,
    expires_at: int | None = None,
    template_id: int = 0,
    message_id: str | None = None,
    additional_parameters: Iterable[str] = (),
    player_names: bool = False,
) -> str:
    """Deliver an inbox message (keys are localization keys). Returns its id. A message_id that
    already exists for this player is left untouched (idempotent one-off messages).

    The client shows string.Format(localized subject / body, additional_parameters): every {n} of the texts needs its
    parameter (a missing one shows the raw "{0}"), so a mismatch is refused here (`check_parameters`).
    `expires_at` (game time) sets the expiry itself instead of `ttl_s` (at least a second from now): pass it for a
    message that ends with something else, never `ttl_s=<end> - now` (the clock may tick between the two reads)."""
    params = list(additional_parameters)
    check_parameters(game, subject_key, body_key, params, player_names)
    now = _now()
    mid = message_id or str(uuid.uuid4())
    msg = pb.InboxMessage(
        id=mid,
        sent_timestamp=now,
        expiry_timestamp=max(now + 1, expires_at) if expires_at is not None else now + ttl_s if ttl_s else 0,
        body_key=body_key,
        sender_key=sender_key,
        subject_key=subject_key,
        template_id=template_id,
        additional_parameters=params,
    )
    for item_id, count in attachments:
        msg.attachments.add(id=item_id, count=count)
    _conn(game).execute(
        "INSERT OR IGNORE INTO inbox_message(public_id, id, sent_at, expires_at, status, message) VALUES (?,?,?,?,?,?)",
        (public_id, mid, now, msg.expiry_timestamp, pb.UNREAD, msg.SerializeToString()),
    )
    return mid


def _ensure_welcome(game: Game, public_id: str) -> None:
    """The welcome mail, once per account. New accounts get the mail template that gamedata
    constants.newAccountInboxMessages names (one id); the client's texts for it are "Welcome Rewards" and the
    worldwide-launch body (the other body, INBOX_MESSAGE_BODY_WELCOME, promises Hiro Hamada for daily quests, the
    soft launch's). Its gift (WELCOME_ATTACHMENTS) is ours: the game's (constants.newAccountLoot 27, a server loot
    table) is not in the client."""
    state = _load_state(game, public_id)
    if state.get("welcome_sent"):
        return
    templates = game.gamedata.single("constants").get("newAccountInboxMessages") or [0]
    send_inbox_message(
        game,
        public_id,
        subject_key="INBOX_MESSAGE_SUBJECT_WELCOME",  # "Welcome Rewards"
        body_key="INBOX_MESSAGE_BODY_WELCOME_WORLDWIDE",  # "Welcome to ... Arena! ..."
        template_id=int(templates[0]),
        attachments=WELCOME_ATTACHMENTS,
        ttl_s=WELCOME_TTL,
        message_id=WELCOME_ID,
    )
    state["welcome_sent"] = True
    _save_state(game, public_id, state)


# Message id prefixes of mail the player needs whatever the inbox shows (Toggles.inbox_reward_mail_only): an email
# verification PIN (email_connect.py).
ALWAYS_SHOWN: set[str] = set()


def _has_reward(game: Game, status: int, m: pb.InboxMessage) -> bool:
    """Whether the client offers something to claim in this mail: it is not claimed yet (the client's mail popup
    shows no attachments for a CLAIMED mail) and one attachment is an item the client knows (its inbox drops an id
    its gamedata inventoryItem table lacks) in a count mark_inbox_message_as_claimed grants (_grant: id and
    count > 0)."""
    items = game.gamedata.by_id("inventoryItem")
    return status != pb.CLAIMED_af10 and any(a.id in items and a.count > 0 for a in m.attachments)


def _visible_messages(game: Game, public_id: str) -> list[pb.InboxMessage]:
    """The player's unexpired, undeleted mail, newest first; with Toggles.inbox_reward_mail_only only mail with
    something to claim (_has_reward) and ALWAYS_SHOWN mail (the rest stays stored, shown again when the toggle is
    off). The one place the inbox is listed and counted from (tests/test_inbox_store.py
    test_every_mail_goes_through_the_inbox_store)."""
    _ensure_welcome(game, public_id)
    now = _now()
    rows = _conn(game).execute(
        "SELECT status, message FROM inbox_message WHERE public_id=? AND status<>? AND (expires_at=0 OR expires_at>?) "
        "ORDER BY sent_at DESC, id",
        (public_id, pb.DELETED, now),
    ).fetchall()
    reward_only = game.settings.toggles.inbox_reward_mail_only
    out = []
    for status, blob in rows:
        m = pb.InboxMessage.FromString(blob)
        _name_league(m)
        if reward_only and not _has_reward(game, status, m) and not m.id.startswith(tuple(ALWAYS_SHOWN)):
            continue
        m.status = status
        out.append(m)
    return out


def unread_inbox_count(game: Game, public_id: str) -> int:
    """Number of unread, unexpired inbox messages the inbox lists (for the home screen badge)."""
    return sum(m.status == pb.UNREAD for m in _visible_messages(game, public_id))


def _message(game: Game, public_id: str, message_id: str) -> tuple[int, pb.InboxMessage]:
    row = _conn(game).execute(
        "SELECT status, message, expires_at FROM inbox_message WHERE public_id=? AND id=?", (public_id, message_id)
    ).fetchone()
    if row is None or row[0] == pb.DELETED:
        raise RpcError(pb.NOT_FOUND, f"no inbox message {message_id}")
    return row[0], pb.InboxMessage.FromString(row[1])


def _set_status(game: Game, public_id: str, message_id: str, status: int) -> None:
    _conn(game).execute(
        "UPDATE inbox_message SET status=? WHERE public_id=? AND id=?", (status, public_id, message_id)
    )


# Mail that is due is delivered when the inbox is looked at (leaderboard contest rank rewards, flash gifts):
# listeners (session) -> None, run before listing / counting the inbox.
INBOX_HOOKS: list = []


def _run_inbox_hooks(session: Session) -> None:
    from arcane_server.handlers import feature_mail  # announcement mail of every scheduled feature

    feature_mail.deliver(session)
    for hook in INBOX_HOOKS:
        hook(session)


@rpc("get_inbox_messages", pb.InboxMessagesRequest)
async def get_inbox_messages(session: Session, req: pb.InboxMessagesRequest) -> pb.InboxMessagesResponse:
    _run_inbox_hooks(session)
    return pb.InboxMessagesResponse(messages=_visible_messages(session.game, session.public_id))


@rpc("count_unread_inbox_messages", pb.InboxUnreadCountRequest)
async def count_unread_inbox_messages(session: Session, req: pb.InboxUnreadCountRequest) -> pb.InboxUnreadCountResponse:
    _run_inbox_hooks(session)
    return pb.InboxUnreadCountResponse(count=unread_inbox_count(session.game, session.public_id))


@rpc("mark_inbox_message_as_read", pb.InboxMarkAsReadRequest)
async def mark_inbox_message_as_read(session: Session, req: pb.InboxMarkAsReadRequest) -> pb.InboxMarkAsReadResponse:
    status, _ = _message(session.game, session.public_id, req.message_id)
    if status == pb.UNREAD:
        _set_status(session.game, session.public_id, req.message_id, pb.READ)
    return pb.InboxMarkAsReadResponse()


@rpc("mark_all_inbox_messages_as_read", pb.InboxMarkAllAsReadRequest)
async def mark_all_inbox_messages_as_read(session: Session, req: pb.InboxMarkAllAsReadRequest) -> pb.InboxMarkAllAsReadResponse:
    # only the mail the inbox lists (inbox_reward_mail_only keeps hidden mail unread for when it is shown again)
    unread = [m.id for m in _visible_messages(session.game, session.public_id) if m.status == pb.UNREAD]
    _conn(session.game).executemany(
        "UPDATE inbox_message SET status=? WHERE public_id=? AND id=? AND status=?",
        [(pb.READ, session.public_id, mid, pb.UNREAD) for mid in unread],
    )
    return pb.InboxMarkAllAsReadResponse()


def _claim_all(session: Session) -> pb.InboxMarkAsClaimedResponse:
    """Empties the inbox: every listed mail with something left to claim is granted, as one delta (nothing left: an
    empty one), and every listed mail is deleted, with a reward or not."""
    game, public_id = session.game, session.public_id
    items = game.gamedata.by_id("inventoryItem")
    mails = _visible_messages(game, public_id)
    res = pb.InboxMarkAsClaimedResponse()
    total: dict[int, int] = {}
    for m in mails:
        if not _has_reward(game, m.status, m):
            continue
        for a in m.attachments:
            if a.id in items and a.count > 0:
                total[a.id] = total.get(a.id, 0) + a.count
    _grant(session, res.inventory_delta, total.items())
    for m in mails:
        _set_status(game, public_id, m.id, pb.DELETED)
    session.save()
    return res


@rpc("mark_inbox_message_as_claimed", pb.InboxMarkAsClaimedRequest)
async def mark_inbox_message_as_claimed(session: Session, req: pb.InboxMarkAsClaimedRequest) -> pb.InboxMarkAsClaimedResponse:
    if not req.message_id:  # the inbox's CLAIM ALL button, which arcane-patcher adds; a mail's id is never empty
        return _claim_all(session)
    status, msg = _message(session.game, session.public_id, req.message_id)
    if status == pb.CLAIMED_af10:
        raise RpcError(pb.BAD_REQUEST, f"inbox message {req.message_id} already claimed")
    if msg.expiry_timestamp and msg.expiry_timestamp <= _now():
        raise RpcError(pb.BAD_REQUEST, f"inbox message {req.message_id} expired")
    res = pb.InboxMarkAsClaimedResponse()
    _grant(session, res.inventory_delta, ((a.id, a.count) for a in msg.attachments))
    _set_status(session.game, session.public_id, req.message_id, pb.CLAIMED_af10)
    session.save()
    return res


@rpc("mark_inbox_message_as_deleted", pb.InboxMarkAsDeletedRequest)
async def mark_inbox_message_as_deleted(session: Session, req: pb.InboxMarkAsDeletedRequest) -> pb.InboxMarkAsDeletedResponse:
    _message(session.game, session.public_id, req.message_id)
    _set_status(session.game, session.public_id, req.message_id, pb.DELETED)
    return pb.InboxMarkAsDeletedResponse()


# --- daily quests (player activities) ------------------------------------------------------------

DAILY_TYPES = {
    pb.DAILY_PLAYER_ACTIVITY,
    pb.DAILY_COMPLETE_ALL,
    pb.DAILY_PVP_ACTIVITY,
    pb.DAILY_WATCH_AD_PLAYER_ACTIVITY,
    pb.DAILY_OPTIONAL_ACTIVITY,
    pb.DAILY_SOCIAL_PVP_ACTIVITY,
}

# Standard daily quest reward, measured on the device (claim_daily_login, instant_battle, buy_store_item activity pushes):
# 20 player XP, 200 gold, 100 level-up potions, VIP doubles the gold and potions.
_DAILY_REWARD = ((PLAYER_XP, 20, False), (GOLD, 200, False), (TRAIN_MAT, 100, False), (GOLD, 200, True), (TRAIN_MAT, 100, True))
# The campaign-tier quests (ELITE / HERO / VILLAIN / GRAND) add 2 gems for VIPs.
_DAILY_REWARD_VIP_GEMS = _DAILY_REWARD + ((GEMS, 2, True),)
ARENA_COIN = 6383990733381336
TOWER_COIN, ALPHA_RUNE, BETA_RUNE, GAMMA_RUNE = 7164861292679830, 248562853627691, 1548088886590623, 1221031952295618
STAMINA_POTIONS = 5120886330556120  # summoner_showdown.STAMINA_ITEM (checked by a test)


@dataclass(frozen=True)
class DailyQuest:
    kind: str  # what record_activity() / record_daily() is called with
    id: int  # PlayerActivity definition id
    name_key: str
    desc_key: str
    required: int
    sort_order: int
    deep_link_location: int = 0
    rewards: tuple[tuple[int, int, bool], ...] = _DAILY_REWARD
    type: int = pb.DAILY_PLAYER_ACTIVITY


# The "Spend <energy>" quests count the energy spent (battle starts and auto-wins, campaign.py), whatever campaign it
# is spent in: the official 2021-10-06 update "Adjusted Grand Battles to require Grand Energy Spend instead (side
# campaigns count!)" next to "Added optional Ascension Energy quest"; the client's texts are "Spend Grand Energy",
# "(Optional) Spend Ascension Energy", "(Optional) Spend Inferno Energy". Their required amounts after that change are
# not known (the known GRAND quest is the earlier one: 3 battles): ours, three battles at the campaign's usual price
# (Grand 12, Ascension and Inferno 14 energy). Keyed by the energy's constants.energyIds name.
ENERGY_QUEST_KIND = {"grandCampaign": "grand_energy", "ascension": "ascension_energy", "inferno": "inferno_energy"}
ENERGY_QUEST_REQUIRED = {"grand_energy": 3 * 12, "ascension_energy": 3 * 14, "inferno_energy": 3 * 14}


# The daily quest set: ids, required counts, sort orders, deep links and rewards as the server content has them (the
# activity pushed by the RPC that progresses it, or a PlayerResponse). Only DAILY_COMPLETE_ARENA_NAME (pvp_battle) is
# not known: its required count, sort order and deep link are ours. DAILY_COMPLETE_TOWER_NAME has a second id with
# smaller rewards (973160740007111: 1,000 tower coins + 10 alpha runes): only the 4229066509788420 one is handed
# out. Two rewards came later (a 2022-07 daily quest video, player level 54): DAILY_COMPLETE_GRAND_NAME also gives 450
# Stamina Potions (Summoner Showdown: "Stamina Potions can be obtained from Daily Quests"), DAILY_COMPLETE_GRANDARENA_NAME
# 1,000 gold (VIP another 1,000). Callers of each kind:
#   daily_login: home (claiming the check-in reward); hero/villain/grand/elite/campaign battles: campaign (wins);
#   daily_event_battle, tower_battle: events (wins); pvp_battle, tournament_battle: pvp (any result);
#   open_pack, exchange_purchase: this module.
DAILY_QUESTS: tuple[DailyQuest, ...] = (
    DailyQuest("daily_login", 1795859485178540, "DAILY_COMPLETE_LOGIN_NAME", "DAILY_COMPLETE_LOGIN_DESC", 1, 55, 14),
    DailyQuest("elite_battle", 3584528924567838, "DAILY_COMPLETE_HARD_NAME", "DAILY_COMPLETE_HARD_DESC", 3, 30, 3,
               _DAILY_REWARD_VIP_GEMS),
    DailyQuest("hero_campaign_battle", 805047373928124, "DAILY_COMPLETE_HERO_NAME", "DAILY_COMPLETE_THREE_HERO_DESC", 3, 40, 3,
               _DAILY_REWARD_VIP_GEMS),
    DailyQuest("open_pack", 4129999436174124, "DAILY_OPEN_PACK_NAME", "DAILY_OPEN_PACK_DESC", 1, 50, 10),
    DailyQuest("tournament_battle", 1034728672288131, "DAILY_COMPLETE_GRANDARENA_NAME", "DAILY_COMPLETE_GRANDARENA_DESC", 1, 51, 24,
               ((PLAYER_XP, 20, False), (GEMS, 10, False), (ARENA_COIN, 250, False), (GOLD, 1000, False),
                (ARENA_COIN, 250, True), (GOLD, 1000, True))),
    DailyQuest("pvp_battle", 8959103870163668, "DAILY_COMPLETE_ARENA_NAME", "DAILY_COMPLETE_ARENA_DESC", 1, 52, 11),
    DailyQuest("campaign_battle", 3828392954528029, "PLAYER_ACTIVITY_BATTLE_5_NAME", "PLAYER_ACTIVITY_BATTLE_5_DESC", 5, 60, 3),
    DailyQuest("villain_campaign_battle", 6161851365152565, "DAILY_COMPLETE_VILLAIN_NAME", "DAILY_COMPLETE_VILLAIN_DESC", 3, 70, 3,
               _DAILY_REWARD_VIP_GEMS),
    DailyQuest("exchange_purchase", 1896051017321244, "DAILY_SUPPLY_PURCHASE_NAME", "DAILY_SUPPLY_PURCHASE_DESC", 1, 80, 9,
               ((PLAYER_XP, 20, False), (GOLD, 2000, False), (TRAIN_MAT, 100, False), (GOLD, 2000, True),
                (TRAIN_MAT, 100, True), (GEMS, 2, True))),
    DailyQuest("grand_energy", 3957030398550985, "DAILY_COMPLETE_GRAND_NAME", "DAILY_COMPLETE_GRAND_DESC",
               ENERGY_QUEST_REQUIRED["grand_energy"], 90, 3,
               _DAILY_REWARD_VIP_GEMS[:3] + ((STAMINA_POTIONS, 450, False),) + _DAILY_REWARD_VIP_GEMS[3:]),
    DailyQuest("daily_event_battle", 8100329009199142, "DAILY_COMPLETE_CHALLENGE_NAME", "DAILY_COMPLETE_CHALLENGE_DESC", 1, 100, 7),
    DailyQuest("tower_battle", 4229066509788420, "DAILY_COMPLETE_TOWER_NAME", "DAILY_COMPLETE_TOWER_DESC", 1, 120, 12,
               ((PLAYER_XP, 20, False), (GOLD, 200, False), (TRAIN_MAT, 100, False), (TOWER_COIN, 4200, False),
                (ALPHA_RUNE, 100, False), (BETA_RUNE, 30, False), (GAMMA_RUNE, 10, False), (GOLD, 200, True),
                (TRAIN_MAT, 100, True))),
)
# Optional daily quests (DAILY_OPTIONAL_ACTIVITY: not needed for the complete-all chest):
# 2021-04-01 a PvP wins quest paying gold (20k at level 61+, VIP +10k; scaled per player level: _pvp_win_gold),
# 2021-10 an Ascension Energy quest and a Club Dungeon quest (now Club Expedition: DAILY_COMPLETE_CLUB_DUNGEON_DESC),
# 2023-02-14 a daily free Inferno Energy quest, 2023-05-05 an Inferno campaign quest ("(Optional) Spend Inferno
# Energy"). The Club Expedition one is known
# (id, 1 battle, sort 135, deep link 29, the standard reward; counted when the battle starts). The other four's
# definition ids, required counts, sort orders and the rewards other than the PvP gold are not known: ours
# (ids in an unused range).
OPTIONAL_QUESTS: tuple[DailyQuest, ...] = (
    DailyQuest("pvp_win", 9100000000000001, "DAILY_PVP_OPTIONAL_NAME", "DAILY_PVP_OPTIONAL_DESC", 3, 200, 11,
               rewards=(), type=pb.DAILY_OPTIONAL_ACTIVITY),
    DailyQuest("ascension_energy", 9100000000000002, "DAILY_COMPLETE_ASCENSION_NAME", "DAILY_COMPLETE_ASCENSION_DESC",
               ENERGY_QUEST_REQUIRED["ascension_energy"], 210, 3, type=pb.DAILY_OPTIONAL_ACTIVITY),
    DailyQuest("inferno_energy", 9100000000000005, "DAILY_COMPLETE_INFERNO_NAME", "DAILY_COMPLETE_INFERNO_DESC",
               ENERGY_QUEST_REQUIRED["inferno_energy"], 220, 3, type=pb.DAILY_OPTIONAL_ACTIVITY),
    DailyQuest("expedition_battle", 3773796326350098, "DAILY_COMPLETE_CLUB_DUNGEON_NAME",
               "DAILY_COMPLETE_CLUB_DUNGEON_DESC", 1, 135, 29, type=pb.DAILY_OPTIONAL_ACTIVITY),
    DailyQuest("inferno_energy_gift", 9100000000000004, "INFERNO_ENERGY_DAILY_GIFT_TITLE",
               "INFERNO_ENERGY_DAILY_GIFT_DESC", 1, 230, 3, type=pb.DAILY_OPTIONAL_ACTIVITY),
)
PVP_WIN_GOLD, PVP_WIN_GOLD_VIP, PVP_WIN_GOLD_LEVEL = 20000, 10000, 61


def _pvp_win_gold(level: int) -> tuple[tuple[int, int, bool], ...]:
    """20k gold at level 61+, VIP +10k; below 61 in proportion to the level (the scale is ours)."""
    f = min(max(int(level), 1), PVP_WIN_GOLD_LEVEL) / PVP_WIN_GOLD_LEVEL
    return ((GOLD, max(100, int(round(PVP_WIN_GOLD * f, -2))), False), (GOLD, max(100, int(round(PVP_WIN_GOLD_VIP * f, -2))), True))


def _quest_activity(q: DailyQuest, ref: int, level: int) -> pb.PlayerActivity:
    a = pb.PlayerActivity(
        definition_id=q.id, name=q.name_key, description=q.desc_key, type=q.type,
        required_value=q.required, sort_order=q.sort_order, deep_link_location=q.deep_link_location,
        telemetry_ref_id=ref,
    )
    for item_id, count, vip_only in q.rewards or (_pvp_win_gold(level) if q.kind == "pvp_win" else ()):
        a.rewards.add(id=item_id, count=count, vip_exclusive=vip_only)
    return a


# The watch-a-video daily quest (DAILY_WATCH_AD, OPTIONAL_WATCH_AD_*), measured on the device:
# 3 videos a day, each one claimed on its own for 3 gems
# (claim_activity
# right after the video; the activity stays with current_value + 1, pushed back in the same response). After the
# last one it goes like any claimed quest (the client would keep offering CLAIM on a 3/3 quest).
WATCH_AD_ID = 7756544297942547
WATCH_AD_REQUIRED = 3
WATCH_AD_REWARDS = ((GEMS, 3),)
# The complete-all-daily-quests chest (measured on the device).
COMPLETE_ALL_ID = 4274494371632522
COMPLETE_ALL_REWARDS = ((4252354700696583, 1), (GEMS, 10), (6490301028561825, 1), (PLAYER_XP, 20))


def _daily_activities(now: int, level: int = 1) -> list[pb.PlayerActivity]:
    ref = _day_start(now)
    out = [_quest_activity(q, ref, level) for q in DAILY_QUESTS + OPTIONAL_QUESTS]
    out.append(_watch_ad_activity(ref))
    a = pb.PlayerActivity(
        definition_id=COMPLETE_ALL_ID, name="PLAYER_ACTIVITY_ALL", description="PLAYER_ACTIVITY_ALL_DESC",
        type=pb.DAILY_COMPLETE_ALL, required_value=1, sort_order=1000, deep_link_location=4, telemetry_ref_id=ref,
    )
    for item_id, count in COMPLETE_ALL_REWARDS:
        a.rewards.add(id=item_id, count=count)
    out.append(a)
    return out


def _watch_ad_activity(ref: int) -> pb.PlayerActivity:
    a = pb.PlayerActivity(definition_id=WATCH_AD_ID, name="OPTIONAL_WATCH_AD_NAME", description="OPTIONAL_WATCH_AD_DESC",
                          type=pb.DAILY_WATCH_AD_PLAYER_ACTIVITY, required_value=WATCH_AD_REQUIRED, telemetry_ref_id=ref)
    for item_id, count in WATCH_AD_REWARDS:
        a.rewards.add(id=item_id, count=count)
    return a


def _conform_daily(p: pb.Player) -> bool:
    """Bring today's quests handed out from an older version of the tables (other id, count, sort order, deep link
    or rewards for the same quest) in line with DAILY_QUESTS / OPTIONAL_QUESTS, keeping their progress."""
    by_name = {(q.type, q.name_key): q for q in DAILY_QUESTS + OPTIONAL_QUESTS}
    changed = False
    for i, a in enumerate(p.activities):
        q = by_name.get((a.type, a.name))
        if q is None:
            continue
        fresh = _quest_activity(q, a.telemetry_ref_id, p.level)
        if not q.rewards:  # level-scaled (PvP wins): keep what was handed out today
            del fresh.rewards[:]
            fresh.rewards.extend(a.rewards)
        fresh.current_value = a.current_value
        if fresh != a:
            p.activities[i].CopyFrom(fresh)
            changed = True
    return changed


def _login_quest_without_reward(p: pb.Player, now: int) -> bool:
    """With the month's calendar claimed to its end there is no check-in reward to collect: today's "Collect Daily
    Check-in Reward" counts as done, or it (and the complete-all chest) could not be finished until the next month."""
    from arcane_server.handlers.home import calendar_finished

    quest = next(q for q in DAILY_QUESTS if q.kind == "daily_login")
    a = next((a for a in p.activities if a.definition_id == quest.id and a.type == quest.type), None)
    if a is None or a.current_value >= a.required_value or not calendar_finished(p, now):
        return False
    a.current_value = a.required_value
    return True


def refresh_daily_activities(session: Session) -> bool:
    """Daily reset (player's local midnight): replace the player's daily quests with a fresh set and move
    `day_end_timestamp`. Idempotent within a day; returns True (and saves) when it reset.
    Also refreshes the passholder season quests (passport.refresh)."""
    passport.refresh(session)
    from arcane_server.handlers.sorcery_surge import expire_multiplier

    if expire_multiplier(session.player, _now()):
        session.save()
    if tutorial.in_tutorial(session.game, session.public_id):
        return False  # during the tutorial the only quest is MAGICAL BEGINNINGS (tutorial.py)
    _hand_out_achievements(session)
    now = _now()
    vip.deliver_gifts(session, now)
    today = _day_start(now)
    state = _load_state(session.game, session.public_id)
    p = session.player
    conformed = _conform_daily(p)
    current = {a.definition_id for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY}
    if state.get("daily_day") == today and current <= {q.id for q in DAILY_QUESTS}:
        changed = conformed
        if state.get("arena_pack_day") != today:  # today's set predates the Arena Pack (arena_pack.py)
            p.activities.extend(arena_pack.activities(session.game.gamedata, today))
            changed = True
        if state.get("optional_day") != today:
            # today's set was handed out before the optional quests existed: add them, keep the rest
            p.activities.extend(_quest_activity(q, today, p.level) for q in OPTIONAL_QUESTS)
            changed = True
        if state.get("watch_ad_done") != today and not any(
                a.type == pb.DAILY_WATCH_AD_PLAYER_ACTIVITY for a in p.activities):  # (today's set predates it)
            p.activities.append(_watch_ad_activity(today))
            changed = True
        if _login_quest_without_reward(p, now):
            changed = True
        if not changed:
            return False  # (a set from an older quest list is replaced at once)
    else:
        keep = [a for a in p.activities if a.type not in DAILY_TYPES]
        del p.activities[:]
        p.activities.extend(keep)
        p.activities.extend(_daily_activities(now, p.level))
        p.activities.extend(arena_pack.activities(session.game.gamedata, today))  # the daily Arena Pack (own module)
        _login_quest_without_reward(p, now)
        p.day_end_timestamp = day_end(now)
    state["daily_day"] = state["optional_day"] = state["arena_pack_day"] = today
    _save_state(session.game, session.public_id, state)
    session.save()
    return True


def _hand_out_achievements(session: Session) -> None:
    """Hand out unclaimed built-in lifetime quests (one active stage per line, content/home/lifetime_quests.json) and
    operator achievements (content/live/achievements.json), and refresh state-derived progress; the client is told
    each one handed out or moved (refresh_lifetime_progress keeps them current after every RPC).

    If the player already holds a stage of a line (e.g. an imported account), earlier stages of that line are
    recorded as claimed and progress continues from that stage without re-offering earlier stages."""
    from arcane_server import lifetime_quests, live_content

    state = _load_state(session.game, session.public_id)
    claimed = set(state.get("lifetime_claimed", []))
    counts = dict(state.get("lifetime_counts", {}))
    by_id = {a.definition_id: a for a in session.player.activities if a.type == pb.LIFETIME_PLAYER_ACTIVITY}
    by_desc = {(a.name, a.description): a for a in session.player.activities if a.type == pb.LIFETIME_PLAYER_ACTIVITY}
    changed = False
    state_changed = False

    for ln in lifetime_quests.lines():
        existing_idx = None
        existing = None
        for idx, s in enumerate(ln.stages):
            found = by_id.get(s.activity.definition_id) or by_desc.get((s.activity.name, s.activity.description))
            if found is not None:
                existing_idx = idx
                existing = found
                break
        if existing is not None and existing_idx is not None:
            earlier = {s.activity.definition_id for s in ln.stages[:existing_idx]}
            if not earlier <= claimed:
                claimed |= earlier
                state_changed = True
            if ln.kind not in lifetime_quests.STATE_KINDS and existing.current_value > int(counts.get(ln.kind, 0)):
                counts[ln.kind] = int(existing.current_value)
                state_changed = True
            continue

        stage = next((s for s in ln.stages if s.activity.definition_id not in claimed), None)
        if stage is None:
            continue
        val = (lifetime_quests.state_value(session, stage) or 0) if stage.kind in lifetime_quests.STATE_KINDS else int(
            counts.get(stage.kind, 0))
        a = pb.PlayerActivity()
        a.CopyFrom(stage.activity)
        a.current_value = val
        session.player.activities.append(a)
        by_id[a.definition_id] = a
        changed = True
        _push_activity(session, a)

    for _, a in live_content.achievements():
        if a.definition_id not in by_id and a.definition_id not in claimed:
            copy = pb.PlayerActivity()
            copy.CopyFrom(a)
            session.player.activities.append(copy)
            by_id[copy.definition_id] = copy
            changed = True
            _push_activity(session, copy)

    for a in lifetime_quests.refresh_state(session):
        changed = True
        _push_activity(session, a)

    if state_changed:
        state["lifetime_claimed"] = sorted(claimed)
        state["lifetime_counts"] = counts
        _save_state(session.game, session.public_id, state)
    if changed:
        session.save()


def achievement_problems() -> list[str]:
    """Startup check: every achievement and built-in lifetime quest uses a known kind."""
    from arcane_server import lifetime_quests, live_content

    kinds = {q.kind for q in DAILY_QUESTS + OPTIONAL_QUESTS}
    live_probs = [f"content/{live_content.ACHIEVEMENTS}: achievement {a.definition_id} has kind {k!r}, not one of "
                  f"{sorted(kinds)}" for k, a in live_content.achievements() if k not in kinds]
    return lifetime_quests.problems(kinds) + live_probs


def start_daily_quests(session: Session) -> None:
    """After the tutorial: hand out today's daily quests now and tell the client."""
    if refresh_daily_activities(session):
        for a in session.player.activities:
            if a.type in DAILY_TYPES:
                _push_activity(session, a)


def _push_activity(session: Session, a: pb.PlayerActivity) -> None:
    session.pending_dynamic.append(
        pb.DynamicMessage(type=pb.PLAYER_ACTIVITY_DYNAMIC_MESSAGE, payload=a.SerializeToString())
    )


def refresh_lifetime_progress(session: Session, rpc_name: str) -> None:
    """AFTER_RPC: what the RPC changed (a level, a hero, a friend, a map cleared) moves the held state-derived lifetime
    quests, and the client is told in the same response (it shows a quest done and offers CLAIM from what it holds)."""
    from arcane_server import lifetime_quests

    if not session.game.has_player(session.public_id):
        return
    risen = lifetime_quests.refresh_state(session)
    for a in risen:
        _push_activity(session, a)
    if risen:
        session.save()


AFTER_RPC.append(refresh_lifetime_progress)


def _update_complete_all(session: Session) -> None:
    p = session.player
    remaining = sum(1 for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY)
    for a in p.activities:
        if a.type == pb.DAILY_COMPLETE_ALL and remaining == 0 and a.current_value < a.required_value:
            a.current_value = a.required_value
            _push_activity(session, a)


def record_activity(session: Session, kind: str, amount: int = 1) -> None:
    """Progress the daily quest `kind` (see DAILY_QUESTS) and the passholder quests of the same kind, and
    notify the client. Does not save: the caller saves the player after its own state change."""
    if kind in passport.COUNTED_KINDS:
        passport.record(session, kind, amount)
    record_daily(session, kind, amount)


def energy_spent(session: Session, energy_item: int, amount: int) -> None:
    """Campaign energy spent (battle start or auto-win): the "Spend <energy>" daily quests (ENERGY_QUEST_KIND)."""
    from arcane_server import energy

    name = next((k for k, v in energy.energy_ids(session.game.gamedata).items() if v == energy_item), None)
    if amount > 0 and (kind := ENERGY_QUEST_KIND.get(name or "")):
        record_daily(session, kind, amount)


def record_daily(session: Session, kind: str, amount: int = 1) -> None:
    """Progress only the daily quest `kind` (for callers that progress passholder quests themselves)."""
    refresh_daily_activities(session)
    from arcane_server import lifetime_quests, live_content

    lt_ids = {s.activity.definition_id for s in lifetime_quests.all_stages() if s.kind == kind}
    if lt_ids:
        state = _load_state(session.game, session.public_id)
        counts = state.setdefault("lifetime_counts", {})
        counts[kind] = int(counts.get(kind, 0)) + amount
        _save_state(session.game, session.public_id, state)
    ach = {a.definition_id for k, a in live_content.achievements() if k == kind} | lt_ids
    for a in session.player.activities:
        if a.type == pb.LIFETIME_PLAYER_ACTIVITY and a.definition_id in ach and a.current_value < a.required_value:
            a.current_value += amount
            _push_activity(session, a)
    quest = next((q for q in DAILY_QUESTS + OPTIONAL_QUESTS if q.kind == kind), None)
    if quest is None:
        log.warning("record_activity: unknown kind %r", kind)
        return
    for a in session.player.activities:
        if a.definition_id == quest.id and a.type == quest.type:
            a.current_value += amount
            _push_activity(session, a)
            return


@rpc("claim_activity", pb.ClaimActivityRequest)
async def claim_activity(session: Session, req: pb.ClaimActivityRequest) -> pb.ClaimActivityResponse:
    refresh_daily_activities(session)
    p = session.player
    idx = next((i for i, a in enumerate(p.activities) if a.definition_id == req.definition_id), None)
    if idx is None:
        raise RpcError(pb.NOT_FOUND, f"no activity {req.definition_id}")
    a = p.activities[idx]
    if a.type == pb.DAILY_WATCH_AD_PLAYER_ACTIVITY:
        return _claim_watch_ad(session, a)
    from arcane_server.handlers import leaderboards

    if leaderboards.is_quest(a):  # carries a contest's battle tracker; no quest list shows it (leaderboards.py)
        raise RpcError(pb.BAD_REQUEST, f"activity {a.definition_id} is a contest quest")
    passport.check_claim(session, a)
    if a.current_value < a.required_value:
        raise RpcError(pb.BAD_REQUEST, f"activity {a.definition_id} not complete ({a.current_value}/{a.required_value})")
    if a.reward_choices:
        # 1-based: the client sends the selected index + 1
        # (tutorialSkipInfo.skipActivities rewardIndex counts the same way)
        choice = req.reward_choice - 1
        if not 0 <= choice < len(a.reward_choices):
            raise RpcError(pb.BAD_REQUEST, f"bad reward_choice {req.reward_choice}")
        rewards = a.reward_choices[choice].rewards
    else:
        rewards = a.rewards
    res = pb.ClaimActivityResponse(definition_id=a.definition_id, validated=True)
    items = _reward_items(rewards, _is_vip(p, _now()))
    if a.type in DAILY_TYPES and not arena_pack.is_activity(a):  # Sorcery Surge II / III: the server pays the
        # multiplied rewards of the quest list (the client shows x N); the Arena Pack's currency is one pack a day
        from arcane_server.handlers.sorcery_surge import quest_multiplier

        m = quest_multiplier(p, _now())
        items = [(i, int(n * m)) for i, n in items]
    _grant(session, res.inventory_delta, items)
    del p.activities[idx]  # claimed activities disappear from the player
    if a.type == pb.LIFETIME_PLAYER_ACTIVITY:  # an achievement: once per account
        state = _load_state(session.game, session.public_id)
        state["lifetime_claimed"] = sorted(set(state.get("lifetime_claimed", [])) | {a.definition_id})
        _save_state(session.game, session.public_id, state)
        _hand_out_achievements(session)
    passport.apply_level_ups(session, res.inventory_delta)  # passholder XP reward -> tier rewards
    if tutorial.in_tutorial(session.game, session.public_id):
        tutorial.activity_claimed(session, req.definition_id)
        start_daily_quests(session)  # training complete: the daily quests start
    _update_complete_all(session)
    session.save()
    return res


def _claim_watch_ad(session: Session, a: pb.PlayerActivity) -> pb.ClaimActivityResponse:
    """One watched video of the watch-a-video daily quest (the client claims right after the video; the patched
    client plays none): its reward, and one more of today's videos used up. The quest stays
    until the last video of the day."""
    if a.current_value >= a.required_value:
        raise RpcError(pb.BAD_REQUEST, f"all {a.required_value} videos of today already watched")
    p = session.player
    res = pb.ClaimActivityResponse(definition_id=a.definition_id, validated=True)
    _grant(session, res.inventory_delta, _reward_items(a.rewards, _is_vip(p, _now())))
    a.current_value += 1
    if a.current_value < a.required_value:
        _push_activity(session, a)
    else:
        p.activities.remove(a)
        state = _load_state(session.game, session.public_id)
        state["watch_ad_done"] = _day_start(_now())
        _save_state(session.game, session.public_id, state)
    session.save()
    return res


# --- store ---------------------------------------------------------------------------------------


def original_store() -> pb.StoreResponse:
    """The content store (content/store/store.json; a fresh copy)."""
    return content_data.message("store/store.json", "store", pb.StoreResponse)


def original_iap_products() -> list[pb.IapCatalogEntry]:
    """The content IAP catalog (content/store/iap_products.json): product id and USD price."""
    return content_data.messages("store/iap_products.json", "products", pb.IapCatalogEntry)


# Real-money items without a gem price: their USD price x 100 (the content items priced both ways are ~100 gems per
# USD: $9.99 -> 1000, $19.99 -> 2000, $24.99 -> 2500).
GEMS_PER_USD = 100
# The friend gift pack (store_pack_type 3) gives the friend 2800 gems; it costs those 2800 gems (our choice).
FRIEND_GIFT_GEMS = 2800
# Free pack cooldowns (StoreRules.free_no_cooldown off); the content's free ad pack has its own daily limit (10).
FREE_PACK_COOLDOWN_S = {"STORE_ITEM_FREE_PACK_LARGE_NAME": 24 * 3600, "STORE_ITEM_FREE_PACK_MEDIUM_NAME": 4 * 3600}
# "Occasional" (per offer occasion) limits: the 2020 offers are permanent here, so they would be used up for good; they
# reset daily instead (our choice), served as day limits. Lifetime limits stay lifetime (a daily reset let the
# once-only character bundles be bought every day).
_DAILY_INSTEAD = (3,)  # 3 = PurchaseLimitGranularity.Occasional (client)


@dataclass(frozen=True)
class StoreRules:
    """The store's deviations from the content store (config.Toggles)."""

    gem_priced: bool = True  # real-money packs cost gems, gem packs free once a week, 2020 offers permanent (else hidden)
    free_no_cooldown: bool = True  # free packs never cool down (else FREE_PACK_COOLDOWN_S, ad pack daily limit)
    sell_vip: bool = True  # the VIP cards are sold for gems (not vip_forever; also multiplayer)
    sell_passes: bool = True  # the passholder passes are sold for gems (not free_passport_passes; also multiplayer)


def rules_of(game: Game) -> StoreRules:
    t = game.settings.toggles
    gem = t.gem_priced_real_money_packs
    return StoreRules(gem, t.free_packs_no_cooldown, not t.vip_forever, not t.free_passport_passes)


def _is_real_money(it: pb.StoreItem) -> bool:
    return bool(it.iap_product_id_android or it.iap_product_id_ios)


def _is_limited_time(it: pb.StoreItem) -> bool:
    return bool(it.expiry or it.special_offer_end_timestamp)  # the content's are 2020 event offers


def _is_original_paid(it: pb.StoreItem) -> bool:
    """Priced in real money, or a 2020 limited-time offer, in the content store."""
    return _is_real_money(it) or _is_limited_time(it)


def _is_gem_pack(it: pb.StoreItem) -> bool:
    """A pack of only gems with no gem price (real money only in the content store)."""
    return (bool(it.item_counts) and all(c.item_id == GEMS for c in it.item_counts) and not it.is_afriend_gift
            and not it.HasField("cost") and (it.is_free or _is_real_money(it)))


def _keep_store_item(it: pb.StoreItem, rules: StoreRules = StoreRules()) -> bool:
    if vip.is_vip_card(it):
        return rules.sell_vip
    if passport.is_pass_store_item(it):
        return rules.sell_passes
    return rules.gem_priced or not _is_original_paid(it)  # nothing to pay real money with: hidden


@cache
def _usd_prices() -> dict[str, float]:
    return {p.product_id: p.price_usd for p in original_iap_products()}


def _gem_price(it: pb.StoreItem) -> int:
    usd = _usd_prices().get(it.iap_product_id_android) or _usd_prices().get(it.iap_product_id_ios) or 0.0
    return round(usd) * GEMS_PER_USD


def _limits_daily(it: pb.StoreItem) -> None:
    """Occasional limits become day limits (_DAILY_INSTEAD); the tightest one wins. Not for the VIP cards and passes,
    which have their own limits (vip.py, passport.py)."""
    if vip.is_vip_card(it) or passport.is_pass_store_item(it):
        return
    data = it.purchase_limits.purchase_data
    if not any(d.granularity in _DAILY_INSTEAD for d in data):
        return
    allowed = min(d.remaining_purchases for d in data
                  if d.granularity in _DAILY_INSTEAD or d.granularity == pb.DAY_PURCHASE_LIMIT_GRANULARITY)
    keep = [(d.granularity, d.remaining_purchases) for d in data
            if d.granularity not in _DAILY_INSTEAD and d.granularity != pb.DAY_PURCHASE_LIMIT_GRANULARITY]
    del data[:]
    data.add(granularity=pb.DAY_PURCHASE_LIMIT_GRANULARITY, remaining_purchases=allowed)
    for g, n in keep:
        data.add(granularity=g, remaining_purchases=n)


_OFFER_TIMER_FIELDS = (
    "expiry", "special_offer_end_timestamp", "special_offer_popup_frequency_s", "special_offer_popup_before_expire_s",
    "special_offer_vgp_placement_triggers",
)


def _sanitize_store_item(it: pb.StoreItem) -> None:
    """No real money here (toggle gem_priced_real_money_packs): a plain gem pack is free once a week (a first-time
    bonus pack once); the friend gift pack costs FRIEND_GIFT_GEMS; any other real-money item keeps its content gem
    price (else USD x GEMS_PER_USD) and its
    purchase limits; the 2020 limited-time offers are permanent. Client (the item's buy buttons): no IAP
    product id -> GET button (is_free) or the gem price -> buy_store_item."""
    if _is_gem_pack(it):
        it.is_free = True
        it.ClearField("purchase_limits")
        it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
        it.purchase_limits.purchase_data.add(granularity=pb.DAY_PURCHASE_LIMIT_GRANULARITY, remaining_purchases=1)
    elif it.is_afriend_gift:
        it.cost.item_id, it.cost.count = GEMS, FRIEND_GIFT_GEMS
    elif _is_real_money(it) and not it.HasField("cost") and _gem_price(it):
        it.cost.item_id, it.cost.count = GEMS, _gem_price(it)
    _limits_daily(it)
    if passport.is_xp_pack(it):
        it.purchase_limits.purchase_data.add(granularity=passport.XP_PACK_GRANULARITY,
                                             remaining_purchases=passport.XP_PACKS_PER_SEASON)
    for f in _OFFER_TIMER_FIELDS:
        it.ClearField(f)
    it.ClearField("iap_product_id_android")
    it.ClearField("iap_product_id_ios")
    it.ClearField("original_pack_info")


@cache
def _original_paid_ids() -> frozenset[int]:
    """Store items that cost real money, or are limited-time offers, in the content store (gem-priced here)."""
    src = original_store()
    return frozenset(it.id for it in _all_items(src) if _is_original_paid(it) and _keep_store_item(it))


def _filter_items(items, rules: StoreRules) -> list[pb.StoreItem]:
    out = []
    for it in items:
        if it.name_key == passport.GOLD_STORE_NAMES[1]:  # Platinum passes before the Gold ones
            out.extend(_filter_items(passport.platinum_store_items(), rules))
        if _keep_store_item(it, rules):
            c = pb.StoreItem()
            c.CopyFrom(it)
            _sanitize_store_item(c)
            out.append(c)
    return out


# Store items not in the content store, rebuilt (content/store/event_store.json): the event currency chests and packs
# of events we serve (The Path of Peril's Onward Chest, character / spell packs and Onward Coin packs), placed into a
# content store tab (`tab`) after a store item (`after`: its name key) or after another content item (`after`: its
# id), shaped like the content store's event items. Items with `event_group` are on sale only while that event group
# runs (events.catalog windows), with the run's end as their expiry (the client shows it as the pack's event timer).
EVENT_STORE = PROJECT_ROOT / "content" / "store" / "event_store.json"


@dataclass(frozen=True)
class ContentItem:
    tab: int
    after: str  # a content store item's name key, or a content item's id
    item: pb.StoreItem
    event_group: int = 0  # on sale only while this event group runs (0: always)
    details_text: str = ""  # the details popup's text where the card shows none (its subtitle_key otherwise)


@cache
def _content_items() -> tuple[ContentItem, ...]:
    doc = json.loads(EVENT_STORE.read_text(encoding="utf-8"))
    return tuple(ContentItem(int(c["tab"]), str(c["after"]), json_format.ParseDict(c["item"], pb.StoreItem()),
                             int(c.get("event_group", 0)), str(c.get("details_text", ""))) for c in doc["items"])


@cache
def _event_groups() -> dict[int, int]:
    """Store item id -> the event group it is sold with."""
    return {c.item.id: c.event_group for c in _content_items() if c.event_group}


@cache
def _details_texts() -> dict[int, str]:
    """Store item id -> its details popup's text, for the items whose card shows none."""
    return {c.item.id: c.details_text for c in _content_items() if c.details_text}


@cache
def stated_odds() -> dict[int, loot.Table]:
    """Store item id -> its stated drop table (content/store/event_store.json
    `odds`: one slot per card, each dropping, of [item, count, percent]); used instead of the generic table."""
    doc = json.loads(EVENT_STORE.read_text(encoding="utf-8"))
    return {int(c["item"]["id"]): [loot.Slot(tuple(loot.Option(int(i), n, n, pct / 100) for i, n, pct in card))
                                   for card in c["odds"]]
            for c in doc["items"] if c.get("odds")}


def _anchor(items, after: str) -> int | None:
    """Index of the item `after` names (a name key or an id) in `items`."""
    return next((i for i, x in enumerate(items) if x.name_key == after or str(x.id) == after), None)


def _with_content_items(src: pb.StoreResponse) -> pb.StoreResponse:
    out = pb.StoreResponse()
    out.CopyFrom(src)
    for c in _content_items():
        tab = next(t for t in out.tabs if t.id == c.tab)
        items = list(tab.items)
        items.insert(_anchor(items, c.after) + 1, c.item)
        del tab.items[:]
        tab.items.extend(items)
    _add_chest_contents(out)
    return out

# Characters added to the content store's chests later (content/store/chest_contents.json): store item id -> the
# ItemCountRanges added to its contents. A multi-pack (_5X_ / _10X_ of the same name) lists them summed up, as its
# content does (8..50 -> 8..250 / 8..500).
CHEST_CONTENTS = "store/chest_contents.json"


@cache
def _chest_additions() -> dict[int, tuple[pb.ItemCountRange, ...]]:
    return {int(a["store_item"]): tuple(pb.ItemCountRange(item_id=int(i["item_id"]), count_min=int(i["count_min"]),
                                                          count_max=int(i["count_max"])) for i in a["items"])
            for a in content_data.doc(CHEST_CONTENTS)["additions"]}


def _multi_of(name_key: str) -> tuple[str, int]:
    """(the single pack's name key, openings) of a multi-pack name; (name_key, 1) for a single pack."""
    for tag, n in _MULTI:
        if tag in name_key:
            return name_key.replace(tag, "_"), n
    return name_key, 1


def _add_chest_contents(store: pb.StoreResponse) -> None:
    """Adds CHEST_CONTENTS to its chests and their multi-packs (contents kept in item id order, as in the content)."""
    adds = _chest_additions()
    names = {it.name_key: adds[it.id] for it in _all_items(store) if it.id in adds}
    for it in _all_items(store):
        single, n = _multi_of(it.name_key)
        extra = adds.get(it.id) if n == 1 else names.get(single)
        if not extra:
            continue
        rows = list(it.item_counts) + [pb.ItemCountRange(item_id=x.item_id, count_min=x.count_min,
                                                         count_max=x.count_max * n) for x in extra]
        del it.item_counts[:]
        it.item_counts.extend(sorted(rows, key=lambda r: r.item_id))


def chest_problems(game: Game) -> list[str]:
    """Startup check of CHEST_CONTENTS: each chest is a content store item, each addition a gamedata character
    token the chest does not list yet, with a count range."""
    src = {it.id: it for it in _all_items(original_store())}
    tokens = {int(u["promotionMaterial"]) for u in game.gamedata.table("unit")
              if u.get("obtainable") and u.get("promotionMaterial")}
    out = []
    for sid, extra in _chest_additions().items():
        it = src.get(sid)
        if it is None:
            out.append(f"{CHEST_CONTENTS}: store item {sid} is not in the store")
            continue
        listed = {c.item_id for c in it.item_counts}
        for x in extra:
            if x.item_id not in tokens:
                out.append(f"{CHEST_CONTENTS}: {it.name_key}: {x.item_id} is no obtainable character's token")
            if x.item_id in listed:
                out.append(f"{CHEST_CONTENTS}: {it.name_key}: {x.item_id} is listed twice")
            listed.add(x.item_id)
            if not 0 < x.count_min <= x.count_max:
                out.append(f"{CHEST_CONTENTS}: {it.name_key}: {x.item_id} has no count range")
    return out


# Chests whose contents follow the player's level (content/store/chest_levels.json; what is known and what is an
# estimate: docs/DIFFERENCES.md "忠誠幣寶箱"): each card is `draws` picks at equal odds among the items it holds at the
# player's level. The store lists them per player (_personalize); at the recorded level they are the recorded contents.
CHEST_LEVELS = "store/chest_levels.json"


@dataclass(frozen=True)
class LevelledItem:
    range: tuple[int, int, int]  # item id, count_min, count_max
    min_level: int
    max_level: int  # 0: no upper end

    def at(self, level: int) -> bool:
        return self.min_level <= level and not 0 < self.max_level < level


@dataclass(frozen=True)
class ChestCard:
    draws: int
    items: tuple[LevelledItem, ...]


@cache
def _levelled_chests() -> dict[int, tuple[ChestCard, ...]]:
    return {int(c["store_item"]): tuple(
        ChestCard(int(card["draws"]), tuple(
            LevelledItem((int(i["item_id"]), int(i["count_min"]), int(i["count_max"])), int(i.get("min_level", 0)),
                         int(i.get("max_level", 0))) for i in card["items"])) for card in c["cards"])
        for c in content_data.doc(CHEST_LEVELS)["chests"]}


def _levelled_contents(cards: tuple[ChestCard, ...], level: int) -> list[pb.ItemCountRange]:
    """What the chest lists at `level`, in item id order (as recorded); a card of one item is guaranteed."""
    rows = []
    for card in cards:
        held = [i.range for i in card.items if i.at(level)]
        rows += [pb.ItemCountRange(item_id=i, count_min=lo, count_max=hi, guaranteed=len(held) == 1)
                 for i, lo, hi in held]
    return sorted(rows, key=lambda r: r.item_id)


def _levelled_table(val: loot.Valuation, cards: tuple[ChestCard, ...], it: pb.StoreItem) -> loot.Table:
    """The drop table of what this copy of the chest lists (_levelled_contents)."""
    listed = {c.item_id: c for c in it.item_counts}
    out: loot.Table = []
    for card in cards:
        held = [listed[i] for i in dict.fromkeys(x.range[0] for x in card.items) if i in listed]
        if held:
            slot = loot.even_slot(val, [(c.item_id, c.count_min, c.count_max) for c in held])
            out += [slot] * card.draws
    return out


def chest_level_problems(game: Game) -> list[str]:
    """Startup check of CHEST_LEVELS: each chest is a store item without a multi-pack, its items exist, no item is
    listed twice at one level, and some level lists exactly the recorded contents."""
    src = {it.id: it for it in _all_items(base_store())}
    items = game.gamedata.by_id("inventoryItem")
    out = []
    for sid, cards in _levelled_chests().items():
        where = f"{CHEST_LEVELS}: store item {sid}"
        if (it := src.get(sid)) is None:
            out.append(f"{where} is not in the store")
            continue
        if any(_multi_of(x.name_key)[0] == it.name_key and x.name_key != it.name_key for x in src.values()):
            out.append(f"{where}: {it.name_key} has a multi-pack, which would not follow the level")
        entries = [i for card in cards for i in card.items]
        for card in cards:
            if card.draws < 1:
                out.append(f"{where}: a card has {card.draws} draws")
        for e in entries:
            i, lo, hi = e.range
            if i not in items:
                out.append(f"{where}: unknown item {i}")
            if not 0 < lo <= hi:
                out.append(f"{where}: item {i} has no count range")
        starts = sorted({1} | {e.min_level for e in entries} | {e.max_level + 1 for e in entries if e.max_level})
        for level in starts:
            held = [e.range[0] for e in entries if e.at(level)]
            if twice := sorted({i for i in held if held.count(i) > 1}):
                out.append(f"{where}: listed twice at level {level}: {twice}")
        if not any(_levelled_contents(cards, level) == list(it.item_counts) for level in starts):
            out.append(f"{where}: no level lists the contents recorded in store/store.json")
    return out


# Store packs sold in an exchange slot (ShipmentItem.store_item, e.g. the Tower Exchange's SPELLS PACK V): the slot
# carries the pack's card but no contents (content/store/exchange_packs.json, an estimate: the original's odds are not
# known). Each pack is `draws` cards, each `count` of one of `items` at equal odds.
EXCHANGE_PACKS = "store/exchange_packs.json"
EXCHANGE_ADDITIONS = "store/exchange_additions.json"  # slots exchanges got after they were recorded (`_added_slots`)


@cache
def _exchange_pack_contents() -> dict[int, loot.Table]:
    return {int(p["store_item"]): loot.split_draws([(int(i), p["count"] * p["draws"]) for i in p["items"]], p["draws"])
            for p in content_data.doc(EXCHANGE_PACKS)["packs"]}


def _exchange_templates(game: Game) -> list[pb.Shipment]:
    """Every exchange the server can serve: the store's (captured, raid) and the tower events'."""
    from arcane_server.handlers import events

    return [*_shipment_templates(game.gamedata).values(), *events.catalog(game).exchanges.values()]


def exchange_pack_problems(game: Game) -> list[str]:
    """Startup check: every exchange slot that sells a store pack has its contents in EXCHANGE_PACKS (else buying it
    takes the price and grants nothing), and every listed pack is sold somewhere, its items gamedata items."""
    types = loot.item_types(game.gamedata)
    sold = {slot.store_item.id: slot.store_item.name_key for sh in _exchange_templates(game) for slot in sh.items
            if slot.HasField("store_item")}
    out = [f"exchange slot store item {sid} {name} has no contents: add it to content/{EXCHANGE_PACKS} (its cards and "
           "the items each card picks from)"
           for sid, name in sorted(sold.items()) if not pack_table_of_exchange(sid)]
    for p in content_data.doc(EXCHANGE_PACKS)["packs"]:
        sid = int(p["store_item"])
        if sid not in sold:
            out.append(f"{EXCHANGE_PACKS}: store item {sid} is sold in no exchange")
        if not (p["draws"] > 0 and p["count"] > 0 and p["items"]):
            out.append(f"{EXCHANGE_PACKS}: store item {sid} needs draws, count and items")
        out += [f"{EXCHANGE_PACKS}: store item {sid}: {i} is no gamedata item" for i in p["items"] if int(i) not in types]
    return out


def pack_table_of_exchange(store_item_id: int) -> loot.Table:
    """The drop table of an exchange slot's store pack ([] when there is none)."""
    return list(_exchange_pack_contents().get(store_item_id, ()))


def _event_window(game: Game | None, group: int, now: int):
    """The running window of event group `group` at game time `now` (None: not running, or no game to ask)."""
    from arcane_server.handlers import events

    if game is None:
        return None
    return next((w for w in events.catalog(game).windows(now) if w.group_id == group), None)


def unlisted_highlights(it: pb.StoreItem) -> list[str]:
    """A card's highlighted items its item_counts do not list: the client prints each highlighted item's range in
    item_counts under its icon, and one it does not find as "18,446,744,073,709,551,615 - 0" (its search's start
    values). Every store card built here goes through this check (content_problems of each module)."""
    listed = {c.item_id for c in it.item_counts}
    return [f"store item {it.id} ({it.name_key}): highlighted item {x} is not in item_counts (list it with its count)"
            for x in dict.fromkeys(it.highlighted_items) if x not in listed]


def content_problems(game: Game) -> list[str]:
    """Startup check of content/store/event_store.json: its tab and anchor item exist (content store, or content
    listed before it), its id is new, its price, contents and highlighted items are gamedata items, a real-money price
    is a content IAP product, its images are in the content set's bundles, its texts exist, and its event group
    rotates."""
    from arcane_server.handlers import events
    from arcane_server.handlers.leaderboards import _loc_keys

    src = original_store()
    items, bundles, keys = game.gamedata.by_id("inventoryItem"), set(game.content.bundle_sizes), _loc_keys(game)
    taken = {it.id for it in _all_items(src)}
    rotating = {g for lane in events.catalog(game).lanes for g in lane.groups} & events.catalog(game).servable_groups()
    placed: dict[int, list] = {t.id: list(t.items) for t in src.tabs}
    out = []
    for c in _content_items():
        it = c.item
        where = f"store item {it.id} ({it.name_key})"
        tab = placed.get(c.tab)
        if tab is None or _anchor(tab, c.after) is None:
            out.append(f"{where}: no tab {c.tab} with item {c.after} before it")
        else:
            tab.insert(_anchor(tab, c.after) + 1, it)
        if it.id in taken:
            out.append(f"{where}: id clashes with an original or another content store item")
        taken.add(it.id)
        if c.event_group and c.event_group not in rotating:
            out.append(f"{where}: event group {c.event_group} is not a served rotating event group")
        ids = [*([it.cost.item_id] if it.HasField("cost") else []), *(c.item_id for c in it.item_counts),
               *it.highlighted_items]
        out += [f"{where}: unknown item {i}" for i in ids if i not in items]
        out += [f"{where}: missing bundle {a.split('/')[0]}" for a in (it.main_image, it.box_back_asset)
                if a and a.split("/")[0] not in bundles]
        out += [f"{where}: unknown localization key {k}" for k in
                (it.name_key, it.sticker_key, it.subtitle_key, c.details_text) if k and k not in keys]
        if _is_real_money(it):
            if it.iap_product_id_android not in _usd_prices():
                out.append(f"{where}: IAP product {it.iap_product_id_android} is not in the original IAP catalog")
        elif not it.HasField("cost") or it.cost.count <= 0:
            out.append(f"{where}: no price")
        if not it.item_counts:
            out.append(f"{where}: no contents")
        out += unlisted_highlights(it)
        listed = {(x.item_id, n) for x in it.item_counts for n in range(x.count_min, x.count_max + 1)}
        for k, slot in enumerate(stated_odds().get(it.id, [])):
            if abs(sum(o.weight for o in slot.options) - 1) > 1e-6:
                out.append(f"{where}: odds card {k} does not add up to 100%")
            out += [f"{where}: odds card {k}: {o.item_id} x{o.lo} not in its contents" for o in slot.options
                    if (o.item_id, o.lo) not in listed]
    return out


@cache
def base_store(rules: StoreRules = StoreRules()) -> pb.StoreResponse:
    """The served store template (no per-player state)."""
    src = _with_content_items(original_store())
    out = pb.StoreResponse()
    for tab in src.tabs:
        t = pb.StoreTab()
        t.CopyFrom(tab)
        for f in ("items", "showcase_items", "shelves", "showcase_item"):
            t.ClearField(f)
        t.items.extend(_filter_items(tab.items, rules))
        if any(store_gear.is_gear_bundle(x) for x in t.items):  # the weekday's daily gear bundles (store_gear.py)
            t.items.extend(_filter_items(store_gear.extra_bundles(), rules))
        if t.id == passholder_chests.TAB:  # the Passholder Chests, after the tab's content items (passholder_chests.py)
            t.items.extend(_filter_items(passholder_chests.store_items(), rules))
        t.showcase_items.extend(_filter_items(tab.showcase_items, rules))
        for shelf in tab.shelves:
            s = pb.StoreShelf()
            s.CopyFrom(shelf)
            s.ClearField("items")
            s.items.extend(_filter_items(shelf.items, rules))
            if s.items:
                t.shelves.append(s)
        if tab.HasField("showcase_item") and _keep_store_item(tab.showcase_item, rules):
            t.showcase_item.CopyFrom(_filter_items([tab.showcase_item], rules)[0])
        if t.items or t.shelves:
            out.tabs.append(t)
    # Home's VIP button opens the store on constants.storeTabs.vipTab; the 2020 content store has no such tab (its VIP
    # cards sit in the Passholder tab), the 2023 store had one (its VIP icon right after the Passholder tab). It holds
    # the VIP cards in the client's VIP layout (item size 6: the standard-vs-VIP comparison and the cards' gem counts);
    # the Passholder tab keeps them too. Its name key: the client has no VIP one (every STORE_TAB_NAME_* reads
    # "STORE"); the Passholder tab's, where the cards were. Only VIP cards fit that layout (the client's store view, item
    # size 6, shows the VIP perk table and draws each item from its vip_data), and it shows no showcase (the client's
    # store never does), so the tab gets none.
    cards = [it for t in out.tabs for it in t.items if vip.is_vip_card(it)]
    if cards:
        out.tabs.add(id=VIP_TAB_ID, sort_order=VIP_TAB_SORT_ORDER, name_key="STORE_TAB_NAME_PASSORT",
                     icon="icons_store/store_tab_vip_icon", item_size=pb.VIP_STORE_ITEM_SIZE, items=cards)
    # Every content store tab has showcase items (mostly real-money gem packs, filtered above); give the
    # emptied ones the first purchasable showcase item (the 10x Ultimate Chest).
    fallback = next(iter(_filter_items((x for t in src.tabs for x in t.showcase_items), rules)), None)
    # The client shows the exchanges (shipments) inside the store: home EXCHANGE opens the store on its first tab
    # with item_size SHIPMENT_STORE_ITEM_SIZE, the 2020 content store has none. The client
    # drops store tabs without items, so it carries one; the exchange view never shows it.
    ex = out.tabs.add(id=EXCHANGE_TAB_ID, sort_order=EXCHANGE_TAB_SORT_ORDER, name_key="SHIPMENT_TITLE",
                      icon="icons_store/store_tab_shipments", item_size=pb.SHIPMENT_STORE_ITEM_SIZE)
    if fallback is not None:
        ex.items.append(fallback)
        for t in out.tabs:
            if not t.showcase_items and t.id != VIP_TAB_ID:
                t.showcase_items.append(fallback)
    return out


@cache
def _store_index(rules: StoreRules = StoreRules()) -> dict[int, pb.StoreItem]:
    idx: dict[int, pb.StoreItem] = {}
    for t in base_store(rules).tabs:
        for it in list(t.items) + [x for s in t.shelves for x in s.items]:
            idx.setdefault(it.id, it)
    return idx


def _all_items(store: pb.StoreResponse) -> Iterable[pb.StoreItem]:
    for t in store.tabs:
        yield from t.items
        yield from t.showcase_items
        if t.HasField("showcase_item"):
            yield t.showcase_item
        for s in t.shelves:
            yield from s.items


def _limits(it: pb.StoreItem) -> list[tuple[int, int]]:
    """(granularity, purchases allowed) of a served (base) item's purchase limits."""
    return [(d.granularity, d.remaining_purchases) for d in it.purchase_limits.purchase_data]


def _left(d: pb.PurchaseLimit) -> int:
    """Purchases left under a personalized limit (the client's "available")."""
    return d.remaining_purchases - d.count


def _used(state: dict, key: str, granularity: int, now: int, weekly: bool = False) -> int:
    if weekly:
        used = state.get("week_count", {}).get(key, {})
        return used.get("n", 0) if used.get("week") == _week_start(now) else 0
    if granularity == pb.DAY_PURCHASE_LIMIT_GRANULARITY:
        used = state.get("day_count", {}).get(key, {})
        return used.get("n", 0) if used.get("day") == _day_start(now) else 0
    # Lifetime: a pack bought while its lifetime limit was served as a day limit (until 2026-11-30) left only its last
    # day's count (day_count): it counts once.
    return max(state.get("bought", {}).get(key, 0), 1 if key in state.get("day_count", {}) else 0)


def _count_purchase(state: dict, key: str, base: pb.StoreItem, now: int) -> None:
    grans = {g for g, _ in _limits(base)}
    if _weekly(base):
        state.setdefault("week_count", {})[key] = {"week": _week_start(now), "n": _used(state, key, 0, now, True) + 1}
        return
    if pb.DAY_PURCHASE_LIMIT_GRANULARITY in grans:
        state.setdefault("day_count", {})[key] = {"day": _day_start(now), "n": _used(state, key, pb.DAY_PURCHASE_LIMIT_GRANULARITY, now) + 1}
    if pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY in grans:
        bought = state.setdefault("bought", {})
        bought[key] = bought.get(key, 0) + 1


def _cooldown_end(it: pb.StoreItem, state: dict, rules: StoreRules) -> int:
    """When a free pack can be claimed again (0: now)."""
    cd = 0 if rules.free_no_cooldown or not it.is_free else FREE_PACK_COOLDOWN_S.get(it.name_key, 0)
    return state.get("free_claimed", {}).get(str(it.id), 0) + cd if cd else 0


def _apply_limits(it: pb.StoreItem, state: dict, now: int, rules: StoreRules = StoreRules()) -> None:
    """Rewrite purchase_limits from the player's state."""
    key = str(it.id)
    if it.is_free and not rules.free_no_cooldown and it.name_key in FREE_PACK_COOLDOWN_S:
        end = _cooldown_end(it, state, rules)
        it.purchase_limits.limit_elapsed_timestamp = end if end > now else NO_LIMIT_TS
        return
    limits = _limits(_store_index(rules).get(it.id, it))
    del it.purchase_limits.purchase_data[:]
    it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
    weekly = _weekly(it)
    for granularity, allowed in limits:
        used = min(allowed, _used(state, key, granularity, now, weekly))
        if weekly and used >= allowed:
            it.purchase_limits.limit_elapsed_timestamp = _week_end(now)  # claimable again next Monday
        elif granularity == pb.DAY_PURCHASE_LIMIT_GRANULARITY and used >= allowed:
            # used up today: the client shows a countdown to this (on a free item even when not used up, so only now)
            it.purchase_limits.limit_elapsed_timestamp = day_end(now)
        # client: available = remaining_purchases - count (count = purchases made, remaining_purchases = the limit;
        # content offers: count 0, remaining 3 -> 3 / 3 available)
        it.purchase_limits.purchase_data.add(granularity=granularity, count=used, remaining_purchases=allowed)


def _first_time_bonus_bought(state: dict, key: str) -> bool:
    """Bought before: recorded since the once-only rule, or a purchase count from before it (day_count / week_count)."""
    return any(key in state.get(k, {}) for k in ("first_time_bonus_bought", "day_count", "week_count", "bought"))


def is_first_time_bonus(it: pb.StoreItem) -> bool:
    """The gem packs with a first-time-bonus sticker (STORE_ITEM_GEMS_*_BONUS_STICKER): the content store sells each
    one once, next to the plain pack of the same size; after that only the plain pack is offered."""
    return it.sticker_key.startswith("STORE_ITEM_GEMS_") and it.sticker_key.endswith("_BONUS_STICKER")


def _personalize(it: pb.StoreItem, state: dict, now: int, rules: StoreRules, session: Session | None) -> bool:
    """This player's copy of a served item: limits, and a pass rewritten for the current season (needs the session).
    False: not offered to this player (or not today: store_gear)."""
    if store_gear.is_gear_bundle(it) and not store_gear.on_sale(it, now):
        return False
    if (group := _event_groups().get(it.id)) is not None:  # an event's pack: only while the event runs
        w = _event_window(session.game if session is not None else None, group, now)
        if w is None:
            return False
        it.expiry = w.end
    if session is not None and vip.is_vip_card(it) and not vip_feature_reached(session.game.gamedata, session.player):
        return False  # VIP opens at level 12 (gamedata lockable feature VIP): no card before then
    if passholder_chests.is_chest(it.id):  # a Passholder Chest: from its player level, listing its tier's gear
        if session is None or not passholder_chests.offered(it.id, session.player.level):
            return False
        it.item_counts.extend(passholder_chests.item_counts(session.game.gamedata, passholder_chests.BY_ID[it.id].tier))
    if session is not None and (cards := _levelled_chests().get(it.id)):
        del it.item_counts[:]
        it.item_counts.extend(_levelled_contents(cards, session.player.level))
    if is_first_time_bonus(it) and _first_time_bonus_bought(state, str(it.id)):
        return False  # the first-time-bonus pack is offered once
    _apply_limits(it, state, now, rules)
    if session is not None and passport.is_xp_pack(it):
        del it.purchase_limits.purchase_data[:]
        it.purchase_limits.purchase_data.add(
            granularity=passport.XP_PACK_GRANULARITY, remaining_purchases=passport.XP_PACKS_PER_SEASON,
            count=min(passport.XP_PACKS_PER_SEASON, passport.xp_packs_bought(session.game, state, str(it.id), now)))
        if store_limits.sold_out(it.purchase_limits):  # bought up this season: again from the next one
            it.purchase_limits.limit_elapsed_timestamp = passport.current_slot(session.game, now).end + 1
    if session is not None and passport.is_pass_store_item(it):
        remaining = passport.personalize_pass_item(session, it)
        if remaining is None:
            return False
        del it.purchase_limits.purchase_data[:]  # one per season run: the player owns the pass or not
        it.purchase_limits.purchase_data.add(granularity=pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY, count=1 - remaining,
                                             remaining_purchases=1)
    if session is not None and vip.is_vip_card(it):
        # at most vip.MAX_HELD of each card running: the cards held count as purchases made ("n / 2 AVAILABLE"); when
        # full, the countdown runs to the end of the first one
        n, freed = vip.held(session.game, session.public_id, it.name_key, now)
        del it.purchase_limits.purchase_data[:]
        it.purchase_limits.purchase_data.add(granularity=pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY,
                                             count=min(n, vip.MAX_HELD), remaining_purchases=vip.MAX_HELD)
        it.purchase_limits.limit_elapsed_timestamp = freed if n >= vip.MAX_HELD else NO_LIMIT_TS
    return True


def _personal_list(items, state: dict, now: int, rules: StoreRules, session: Session | None) -> list[pb.StoreItem]:
    out = []
    for it in items:
        c = pb.StoreItem()
        c.CopyFrom(it)
        if _personalize(c, state, now, rules, session):
            out.append(c)
    return out


def _player_store(state: dict, now: int, rules: StoreRules = StoreRules(), session: Session | None = None) -> pb.StoreResponse:
    store = pb.StoreResponse()
    store.CopyFrom(base_store(rules))
    for t in store.tabs:
        for field in (t.items, t.showcase_items):
            kept = _personal_list(field, state, now, rules, session)
            del field[:]
            field.extend(kept)
        for s in t.shelves:
            kept = _personal_list(s.items, state, now, rules, session)
            del s.items[:]
            s.items.extend(kept)
        if t.HasField("showcase_item"):
            kept = _personal_list([t.showcase_item], state, now, rules, session)
            if kept:
                t.showcase_item.CopyFrom(kept[0])
            else:
                t.ClearField("showcase_item")
    return store


def borrow_showcase(store: pb.StoreResponse, tab: pb.StoreTab) -> None:
    """Every served store tab has showcase items: a tab a module adds gets the store's first one."""
    showcase = next((t.showcase_items for t in store.tabs if t.showcase_items), None)
    if showcase and not tab.showcase_items:
        tab.showcase_items.extend(showcase[:1])


def player_store(session: Session, now: int) -> pb.StoreResponse:
    from arcane_server.handlers import (festivals, login_calendars, mystic_leap, showdown_store, sorcery_surge,
                                     special_offers, stamps)

    state = _load_state(session.game, session.public_id)
    store = _player_store(state, now, rules_of(session.game), session)
    special_offers.add_store_tab(session, store, state)  # the rotating special offers (own module)
    festivals.add_store_items(store, now)  # the month's festival packs (own module)
    mystic_leap.add_store_tab(session, store, state)  # the limited Mystic Leap bundles (own module)
    sorcery_surge.add_store_tabs(session, store, state)  # the lifetime Sorcery Surge packs (own module)
    showdown_store.add_store_tab(session, store, state)  # the Summoner Showdown season's packs (own module)
    arena_pack.add_store_tabs(session, store)  # the daily Arena Pack tabs, hidden (own module)
    login_calendars.add_store_tab(session, store)  # the limited-time login calendars (own module)
    stamps.badge_store(session.game, store)  # stamp badges on the items that earn stamps (own module)
    _add_tutorial_pack(session, store)
    store_limits.settle_store(store, now)  # used-up limits: a cooldown to their reset, or out of the store
    special_offers.add_group_tab(store)  # the column's entry to the special offer / Mystic Leap pages added above
    return store


def _ultimate_chest(rules: StoreRules) -> pb.StoreItem | None:
    return next((it for it in _store_index(rules).values() if it.name_key == "STORE_ITEM_ULTIMATE_CHEST_NAME"), None)


def _tutorial_pack(session: Session) -> pb.StoreItem | None:
    """The tutorial's Ultimate Chest (tutorial.py) while the player still needs it, else None."""
    if not tutorial.show_tutorial_pack(session.game, session.public_id, session.player):
        return None
    it = tutorial.tutorial_pack(_ultimate_chest(rules_of(session.game)), session.player)
    it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
    return it


def _add_tutorial_pack(session: Session, store: pb.StoreResponse) -> None:
    """Put the tutorial pack first in the tab that sells the Ultimate Chests."""
    it = _tutorial_pack(session)
    if it is None:
        return
    for tab in store.tabs:
        if any(x.name_key == "STORE_ITEM_ULTIMATE_CHEST_NAME" for x in tab.items):
            tab.items.insert(0, it)
            return
    if store.tabs:
        store.tabs[0].items.insert(0, it)


def _offered_item(session: Session, store_item_id: int, state: dict, now: int) -> pb.StoreItem:
    """This player's copy of a served item, or the tutorial pack (NOT_FOUND when there is none). Special offers
    (special_offers.py) are not store items here."""
    rules = rules_of(session.game)
    base = _store_index(rules).get(store_item_id)
    if base is None and store_item_id == tutorial.TUTORIAL_PACK_ID:
        base = _tutorial_pack(session)
    if base is None:
        raise RpcError(pb.NOT_FOUND, f"no store item {store_item_id}")
    item = pb.StoreItem()
    item.CopyFrom(base)
    if not _personalize(item, state, now, rules, session):
        raise RpcError(pb.NOT_FOUND, f"store item {store_item_id} is not offered to this player")
    return item


def _free_pack(it: pb.StoreItem) -> bool:
    """A free pack of the store: free, not an ad's reward; gem packs (free once a week here) do not count, the content
    store has none."""
    return it.is_free and not it.rev_sdk_video_ad_type and not _is_gem_pack(it)


def available_free_items(store: pb.StoreResponse, now: int) -> int:
    """How many free packs the player's store offers to take now (home's store part: the client shows the home's
    FREE banner while there is one): neither cooling down nor at a purchase limit."""
    def open_now(it: pb.StoreItem) -> bool:
        lim = it.purchase_limits
        if lim.limit_elapsed_timestamp not in (0, NO_LIMIT_TS) and lim.limit_elapsed_timestamp > now:
            return False
        return all(d.count < d.remaining_purchases for d in lim.purchase_data)

    seen = {it.id: it for tab in store.tabs
            for it in [*tab.items, *(i for shelf in tab.shelves for i in shelf.items)]}
    return sum(1 for it in seen.values() if _free_pack(it) and open_now(it))


def _next_free_ts(state: dict, now: int, rules: StoreRules = StoreRules()) -> int:
    """When the next free pack can be claimed (0 if the store has none). Without cooldowns: always now."""
    free = [it for it in _store_index(rules).values() if _free_pack(it)]
    if not free:
        return 0
    return min(max(now, _cooldown_end(it, state, rules)) for it in free)


_MULTI = (("_10X_", 10), ("_5X_", 5))


@cache
def _valuation(gd: Gamedata) -> loot.Valuation:
    """Gem values of items (loot.Valuation) plus the per-unit price of currencies the store sells alone for gems
    (event coins, ...; the cheapest pack)."""
    types = loot.item_types(gd)
    extra: dict[int, float] = {}
    for it in _store_index(StoreRules()).values():
        if len(it.item_counts) != 1 or not it.HasField("cost") or it.cost.item_id != GEMS or it.cost.count <= 0:
            continue
        c = it.item_counts[0]
        if c.count_min == c.count_max > 0 and types.get(c.item_id) == "CURRENCY":
            extra[c.item_id] = min(extra.get(c.item_id, math.inf), it.cost.count / c.count_min)
    return loot.Valuation(gd, extra)


def _single_pack(it: pb.StoreItem) -> tuple[pb.StoreItem, int]:
    """A multi-pack (NAME contains _5X_/_10X_) is that many openings of its single pack, whose contents it lists
    summed up (e.g. Ultimate Chest 8..80 tokens, 10x 8..800): (single pack, number of openings)."""
    for tag, n in _MULTI:
        if tag in it.name_key:
            name = it.name_key.replace(tag, "_")
            single = next((x for x in _store_index(StoreRules()).values() if x.name_key == name), None)
            if single is not None:
                return single, n
            scaled = pb.StoreItem()
            scaled.CopyFrom(it)
            for c in scaled.item_counts:
                c.count_max = max(c.count_min, round(c.count_max / n))
            return scaled, n
    return it, 1


def pack_table(game: Game, it: pb.StoreItem) -> loot.Table:
    """The drop table of a store pack / special offer / shipment pack: what store_item shows and what opening it
    rolls (loot.pack_table)."""
    if (stated := stated_odds().get(it.id)) is not None:
        return list(stated)
    if passholder_chests.is_chest(it.id):
        return list(passholder_chests.table(game.gamedata, passholder_chests.BY_ID[it.id].tier))
    if exchange := pack_table_of_exchange(it.id):
        return exchange
    if cards := _levelled_chests().get(it.id):
        return _levelled_table(_valuation(game.gamedata), cards, it)
    single, n = _single_pack(it)
    return loot.pack_table(_valuation(game.gamedata), single.item_counts, n)


def _roll_pack(game: Game, it: pb.StoreItem, rng: random.Random) -> list[tuple[int, int]]:
    return loot.roll(pack_table(game, it), rng)


def _reject_iap(req) -> None:
    if req.iap_product_id or req.iap_transaction_id or req.iap_validation_request_body:
        # No billing backend: never grant on an unverifiable receipt.
        raise RpcError(pb.BAD_REQUEST, "real-money purchases are not available on this server")


def _buy(
    session: Session, store_item_id: int, cost_item_id: int, delta: pb.InventoryDelta, gift_to: str | None = None
) -> tuple[pb.StoreItem, dict]:
    """Shared purchase path. Returns the (per-player) item after the purchase and the saved state.
    gift_to: a friend gift pack's receiver; the pack goes by mail (friends.deliver_gift_pack), not to the buyer."""
    rules = rules_of(session.game)
    now = _now()
    state = _load_state(session.game, session.public_id)
    item = _offered_item(session, store_item_id, state, now)  # this player's price, contents and limits
    base = _store_index(rules).get(item.id) or item  # (the tutorial pack is not in the index)
    key = str(base.id)
    p = session.player
    if base.is_free and not rules.free_no_cooldown and base.name_key in FREE_PACK_COOLDOWN_S:
        if _cooldown_end(base, state, rules) > now:
            raise RpcError(pb.BAD_REQUEST, f"free pack {base.id} is cooling down")
        state.setdefault("free_claimed", {})[key] = now
    elif any(_left(d) <= 0 for d in item.purchase_limits.purchase_data):
        raise RpcError(pb.BAD_REQUEST, f"store item {base.id} purchase limit reached")
    if passport.is_xp_pack(base):  # one per season run
        passport.count_xp_pack(session.game, state, key, now)
    elif not passport.is_pass_store_item(base):  # a pass is limited by owning it
        _count_purchase(state, key, base, now)
    if is_first_time_bonus(base):
        state.setdefault("first_time_bonus_bought", {})[key] = now
    if not item.is_free:
        costs = [(item.cost.item_id, item.cost.count)] if item.HasField("cost") else []
        if cost_item_id and cost_item_id != item.cost.item_id:
            alt = [c for c in item.override_costs if c.item_id == cost_item_id]
            if not alt:
                raise RpcError(pb.BAD_REQUEST, f"store item {base.id} can't be paid with {cost_item_id}")
            costs = [(alt[0].item_id, alt[0].count)]
        if not costs and not base.rev_sdk_video_ad_type:
            raise RpcError(pb.BAD_REQUEST, f"store item {base.id} has no price")
        _pay(p, delta, costs)
    items = _roll_pack(session.game, item, random.Random())
    if gift_to is not None:
        from arcane_server.handlers.friends import deliver_gift_pack

        deliver_gift_pack(session.game, session.public_id, gift_to, items)
    else:
        passport.grant_bought(session, delta, items, lambda granted: _grant(session, delta, granted, cards=True))
        if vip.is_vip_card(base):
            vip.buy(session, base, now)
    _save_state(session.game, session.public_id, state)
    p.next_free_store_item_timestamp = _next_free_ts(state, now, rules)
    record_activity(session, "open_pack")
    session.save()
    session.pending_dynamic.append(
        pb.DynamicMessage(type=pb.EXPIRE_RPC_CACHE_MESSAGE, payload=pb.ExpireRpcCacheMessage(rpc_name="store").SerializeToString())
    )
    after = pb.StoreItem()
    after.CopyFrom(base)
    _personalize(after, state, now, rules, session)
    return after, state


def _special_offer(session: Session, store_item_id: int) -> pb.StoreItem | None:
    from arcane_server.handlers import festivals, login_calendars, mystic_leap, special_offers, stamps

    if mystic_leap.is_item(store_item_id):
        return mystic_leap.current_item(session, store_item_id)
    from arcane_server.handlers import sorcery_surge

    if sorcery_surge.is_item(store_item_id):
        return sorcery_surge.current_item(session, store_item_id)
    from arcane_server.handlers import showdown_store

    if showdown_store.is_item(store_item_id):
        return showdown_store.current_item(session, store_item_id)
    if arena_pack.is_item(store_item_id):
        return arena_pack.current_item(session, store_item_id)
    if login_calendars.is_item(store_item_id):
        return login_calendars.current_item(session, store_item_id)
    if (reward := stamps.reward_item(session.game, store_item_id)) is not None:  # a stamp card chest / special slot
        return reward
    return special_offers.current_item(session, store_item_id) or festivals.current_item(store_item_id, _now())


def _exchange_pack(session: Session, store_item_id: int) -> pb.StoreItem | None:
    """A store pack an exchange slot of this player's sells (the Tower Exchange's SPELLS PACK V), for its details
    popup (the client asks store_item for it when the slot is tapped). It is
    bought only through its slot (buy_shipment_item), never as a store item: _offered_item does not know it."""
    if store_item_id in _store_index(rules_of(session.game)):
        return None
    ships, _, _ = _shipments(session)
    slot = next((i for sh in ships for i in sh.items if i.HasField("store_item") and i.store_item.id == store_item_id),
                None)
    if slot is None:
        return None
    item = pb.StoreItem()
    item.CopyFrom(slot.store_item)
    return item


def _detailed_item(session: Session, store_item_id: int) -> pb.StoreItem:
    """The item the details popup (store_item / store_item_info) shows: a special offer, an exchange's pack or this
    player's copy of a store item."""
    return (_special_offer(session, store_item_id) or _exchange_pack(session, store_item_id)
            or _offered_item(session, store_item_id, _load_state(session.game, session.public_id), _now()))


@rpc("store", pb.StoreRequest)
async def store(session: Session, req: pb.StoreRequest) -> pb.StoreResponse:
    return player_store(session, _now())


@rpc("store_item_info", pb.StoreItemInfoRequest)
async def store_item_info(session: Session, req: pb.StoreItemInfoRequest) -> pb.StoreItemInfoResponse:
    offer = _detailed_item(session, req.store_item_id)
    store_limits.settle(offer, _now())  # the details popup's buy buttons: as the store's card (a used-up limit's cooldown)
    return pb.StoreItemInfoResponse(item=offer)


def _ad_chest(rules: StoreRules) -> pb.StoreItem | None:
    """The store's Ad Chest (STORE_ITEM_FREE_AD_NAME): the store item opened by a rewarded video
    (rev_sdk_video_ad_type RVFREE_PACK; 10 a day). Bought with buy_store_item after the video."""
    return next((it for it in _store_index(rules).values() if it.rev_sdk_video_ad_type == pb.RVFREE_PACK), None)


@rpc("get_rv_free_pack_item", pb.GetRVFreePackItemRequest)
async def get_rv_free_pack_item(session: Session, req: pb.GetRVFreePackItemRequest) -> pb.GetRVFreePackItemResponse:
    """The Ad Chest offered on the pack opening screen (another chest for a video; the client asks after a
    level-up and shows it while it has purchases left today). It is the store's Ad Chest with this player's limits.
    Without one the client still reads `item` without checking it (and quits on the
    error): then an item without id, cost or contents."""
    res = pb.GetRVFreePackItemResponse()
    base = _ad_chest(rules_of(session.game))
    if base is not None:
        res.item.CopyFrom(_offered_item(session, base.id, _load_state(session.game, session.public_id), _now()))
    else:
        res.item.cost.SetInParent()
        res.item.purchase_limits.SetInParent()
    return res


@rpc("store_ad_reward", pb.StoreAdRewardRequest)
async def store_ad_reward(session: Session, req: pb.StoreAdRewardRequest) -> pb.StoreAdRewardResponse:
    """The store bonus for a rewarded video (RevSdkRewardType STORE_BONUS; the client (v29) never sends it, the Ad
    Chest is a store item there). gamedata constants.storeAdRewards: entries {maxClaims, loot}; the n-th claim of
    the day takes the first entry with n <= maxClaims, the last maxClaims is the daily limit
    (Player.daily_store_ad_rewards_claimed, reset at the player's midnight). The loot tables are server-side
    and are not known: every tier rolls the Ad Chest's contents."""
    entries = (session.game.gamedata.single("constants").get("storeAdRewards") or {}).get("entries") or []
    p = session.player
    n = p.daily_store_ad_rewards_claimed + 1
    if not entries or n > max(int(e.get("maxClaims", 0)) for e in entries):
        raise RpcError(pb.BAD_REQUEST, "no store ad rewards left today")
    chest = _ad_chest(rules_of(session.game))
    res = pb.StoreAdRewardResponse(validated=True)
    res.inventory_delta.SetInParent()
    if chest is not None:
        _grant(session, res.inventory_delta, _roll_pack(session.game, chest, random.Random()), cards=True)
    p.daily_store_ad_rewards_claimed = n
    res.daily_store_ad_reward_count = n
    session.save()
    return res


@rpc("store_item", pb.StoreItemRequest)
async def store_item(session: Session, req: pb.StoreItemRequest) -> pb.StoreItemResponse:
    """Pack contents ("drop rates" popup): one grant per slot of the pack's drop table (pack_table), options with their
    odds, as the game showed them. The random picks' 50% second slot is the "BONUS CARD
    OPTIONS" grant."""
    from arcane_server.handlers import mystic_leap

    if mystic_leap.is_item(req.store_item_id):
        return mystic_leap.details(session, mystic_leap.BY_ID[req.store_item_id])
    from arcane_server.handlers import sorcery_surge

    if sorcery_surge.is_item(req.store_item_id):
        return sorcery_surge.details(session, sorcery_surge.BY_ID[req.store_item_id])
    it = _detailed_item(session, req.store_item_id)
    res = pb.StoreItemResponse(title_loc_key=it.name_key,
                               short_description_loc_key=_details_texts().get(it.id) or it.subtitle_key)
    n = 0
    for slot in pack_table(session.game, it):
        if slot.bonus:
            key = "STORE_GRANT_SHARED_SLOT_BONUS_NAME"
        else:
            n += 1
            key = f"STORE_GRANT_SHARED_SLOT_{n:02d}_NAME"
        g = res.grants.add(title_loc_key=key, percent_chance=slot.chance)
        for o in slot.options:
            g.options.add(percent_chance=o.weight).item.CopyFrom(pb.ItemCountRange(item_id=o.item_id, count_min=o.lo, count_max=o.hi))
    return res


@rpc("buy_store_item", pb.BuyStoreItemRequest)
async def buy_store_item(session: Session, req: pb.BuyStoreItemRequest) -> pb.BuyStoreItemResponse:
    from arcane_server.handlers import stamps

    res = await _buy_store_item(session, req)
    stamps.after_purchase(session, req, res)  # stamp cards (own module)
    # the bought card's limits as the refreshed store shows them (store_limits: a used-up limit's cooldown)
    shown = next((it for t in res.refreshed_store.tabs for it in t.items if it.id == req.store_item_id), None)
    if shown is not None:  # else it left the store with its last purchase
        res.purchase_limits.CopyFrom(shown.purchase_limits)
    return res


async def _buy_store_item(session: Session, req: pb.BuyStoreItemRequest) -> pb.BuyStoreItemResponse:
    _reject_iap(req)
    from arcane_server.handlers import login_calendars, special_offers

    if login_calendars.is_item(req.store_item_id):
        return await login_calendars.buy(session, req)
    if special_offers.is_offer(req.store_item_id):
        return await special_offers.buy(session, req)
    from arcane_server.handlers import festivals

    if festivals.is_pack(req.store_item_id):
        return await festivals.buy(session, req)

    from arcane_server.handlers import mystic_leap

    if mystic_leap.is_item(req.store_item_id):
        return await mystic_leap.buy(session, req)
    from arcane_server.handlers import sorcery_surge

    if sorcery_surge.is_item(req.store_item_id):
        return await sorcery_surge.buy(session, req)
    from arcane_server.handlers import showdown_store

    if showdown_store.is_item(req.store_item_id):
        return await showdown_store.buy(session, req)
    if arena_pack.is_item(req.store_item_id):
        return await arena_pack.buy(session, req)
    res = pb.BuyStoreItemResponse()
    base = _store_index(rules_of(session.game)).get(req.store_item_id)
    receiver = None
    if base is not None and base.is_afriend_gift:
        from arcane_server.handlers.friends import take_gift_selection

        receiver = take_gift_selection(session.public_id, req.gift_id)
        if receiver is None:
            raise RpcError(pb.BAD_REQUEST, f"gift pack {base.id} needs a friend (friend_gift_select)")
    item, _ = _buy(session, req.store_item_id, req.cost_item_id, res.inventory_delta, gift_to=receiver)
    if receiver is not None:
        res.is_afriend_gift = True
        res.gifted_friend_id = receiver
    now = _now()
    res.purchase_limits.CopyFrom(item.purchase_limits)
    res.next_free_store_item_timestamp = session.player.next_free_store_item_timestamp
    res.refreshed_store.CopyFrom(player_store(session, now))  # the same full store the store RPC returns
    return res


@rpc("buy_store_item_direct", pb.BuyStoreItemDirectRequest)
async def buy_store_item_direct(session: Session, req: pb.BuyStoreItemDirectRequest) -> pb.BuyStoreItemDirectResponse:
    res = pb.BuyStoreItemDirectResponse()
    _buy(session, req.store_item_id, 0, res.inventory_delta)
    return res


@rpc("iap_catalog", pb.IapCatalogRequest)
async def iap_catalog(session: Session, req: pb.IapCatalogRequest) -> pb.IapCatalogResponse:
    return iap_catalog_response()


@cache
def iap_catalog_response() -> pb.IapCatalogResponse:
    """Exactly the product ids the served store references, priced as in the content IAP catalog."""
    prices = {p.product_id: p.price_usd for p in original_iap_products()}
    ids = sorted(
        {pid for it in _all_items(base_store()) for pid in (it.iap_product_id_android, it.iap_product_id_ios) if pid}
    )
    return pb.IapCatalogResponse(products=[pb.IapCatalogEntry(product_id=i, price_usd=prices.get(i, 0.0)) for i in ids])


# --- shipments (exchanges) -----------------------------------------------------------------------

# the store tab the client opens the exchanges in: gamedata constants.storeTabs.shipmentsTab (checked by a test)
EXCHANGE_TAB_ID, EXCHANGE_TAB_SORT_ORDER = 3092145160469865, 110  # sort order ours: after the gems tab
# the store tab home's VIP button opens: gamedata constants.storeTabs.vipTab (checked by a test); sort order ours:
# right after the Passholder tab (80), as the 2023 store's tab column shows it
VIP_TAB_ID, VIP_TAB_SORT_ORDER = 5918528553057363, 85
TOKEN_EXCHANGE = 2585045649094447  # the shipment selling for Token Shop tokens (inventory.TOKEN_SHOP)
_SLOT_NS = uuid.UUID("0f6c55a4-6a43-4c55-9d43-5b6f3c1f6a10")


def original_shipments() -> list[pb.Shipment]:
    """The content exchanges (content/store/shipments.json)."""
    return content_data.messages("store/shipments.json", "shipments", pb.Shipment)


@cache
def _shipment_templates(gd: Gamedata) -> dict[int, pb.Shipment]:
    """The content exchanges with the Stamina Potions slots added (summoner_showdown.with_stamina_slots), plus the
    rebuilt raid exchanges (raids.exchange_templates)."""
    from arcane_server.handlers import raids, summoner_showdown

    out = _with_added_slots(gd, summoner_showdown.with_stamina_slots({s.def_id: s for s in original_shipments()}))
    return out | raids.exchange_templates(gd)


def _added_slots(gd: Gamedata) -> dict[int, list[tuple[pb.ShipmentItem, int]]]:
    """EXCHANGE_ADDITIONS: exchange -> its added slots, each with the player level it is offered from (0: any)."""
    items = gd.by_id("inventoryItem")
    out: dict[int, list[tuple[pb.ShipmentItem, int]]] = {}
    for ex in content_data.doc(EXCHANGE_ADDITIONS)["exchanges"]:
        coin, slots = int(ex["coin"]), out.setdefault(int(ex["def_id"]), [])
        for s in ex["slots"]:
            item, count = int(s["item"]), int(s["count"])
            price = next(int(c["count"]) for c in items[item]["costs"] if int(c["itemId"]) == coin)
            slots.append((pb.ShipmentItem(item=pb.ItemCount(item_id=item, count=count),
                                          cost=pb.ItemCount(item_id=coin, count=price * count)),
                          int(s.get("min_level", 0))))
    return out


def _with_added_slots(gd: Gamedata, templates: dict[int, pb.Shipment]) -> dict[int, pb.Shipment]:
    """The exchanges with their added slots after their own."""
    out = dict(templates)
    for def_id, slots in _added_slots(gd).items():
        sh = pb.Shipment()
        sh.CopyFrom(out[def_id])
        last = max(it.sort_order for it in sh.items)
        for i, (slot, _level) in enumerate(slots, 1):
            sh.items.add().CopyFrom(slot)
            sh.items[-1].sort_order = last + i
        out[def_id] = sh
    return out


@cache
def _levelled_slots(gd: Gamedata) -> dict[int, tuple[int, ...]]:
    """Exchange -> the player levels of its last slots that are offered from a level on, in slot order."""
    return {d: tuple(lv for _slot, lv in slots if lv) for d, slots in _added_slots(gd).items()}


def exchange_addition_problems(game: Game) -> list[str]:
    """Startup check of EXCHANGE_ADDITIONS: the exchange is a recorded one paid in that coin, every item has a price in
    it, and slots with a min_level come last, lowest level first (a hidden slot must not move the others)."""
    items, recorded, out = game.gamedata.by_id("inventoryItem"), {s.def_id: s for s in original_shipments()}, []
    for ex in content_data.doc(EXCHANGE_ADDITIONS)["exchanges"]:
        where, coin, sh = f"content/{EXCHANGE_ADDITIONS} {ex['name']}", int(ex["coin"]), recorded.get(int(ex["def_id"]))
        if sh is None or not sh.items or sh.items[0].cost.item_id != coin:
            out.append(f"{where}: no recorded exchange {ex['def_id']} paid in {coin}")
        for s in ex["slots"]:
            costs = (items.get(int(s["item"])) or {}).get("costs") or ()
            if int(s["count"]) <= 0 or not any(int(c["itemId"]) == coin and c["count"] > 0 for c in costs):
                out.append(f"{where}: {s['name']} ({s['item']}) has no price in {coin}, or a bad count")
        levels = [int(s.get("min_level", 0)) for s in ex["slots"]]
        if levels != sorted(levels):
            out.append(f"{where}: put the slots with a min_level last, lowest level first")
    return out


def _refresh_period(game: Game) -> int:
    return int(game.gamedata.single("constants").get("shipmentRefreshTime") or 6 * 3600)


def _slot_id(public_id: str, def_id: int, period: int, gen: int, idx: int) -> str:
    return str(uuid.uuid5(_SLOT_NS, f"{public_id}:{def_id}:{period}:{gen}:{idx}"))


def _shipment_state(state: dict, def_id: int, period_start: int) -> dict:
    """Per-shipment state, reset when a new rotation period started."""
    ships = state.setdefault("shipments", {})
    s = ships.get(str(def_id))
    if s is None or s.get("period") != period_start:
        s = {"period": period_start, "gen": 0, "purchased": []}
        ships[str(def_id)] = s
    return s


def _build_shipment(public_id: str, tpl: pb.Shipment, s: dict, period_start: int, period: int) -> pb.Shipment:
    out = pb.Shipment()
    out.CopyFrom(tpl)
    out.ClearField("items")
    out.reset_timestamp = period_start + period
    out.occasion_expire_timestamp = 0
    for idx, slot in enumerate(tpl.items):
        it = out.items.add()
        it.CopyFrom(slot)
        it.id = _slot_id(public_id, tpl.def_id, period_start, s["gen"], idx)
        it.purchased = idx in s["purchased"]
    return out


def _shipments(session: Session) -> tuple[list[pb.Shipment], dict, int]:
    now = _now()
    period = _refresh_period(session.game)
    start = now - now % period
    state = _load_state(session.game, session.public_id)
    out = []
    for def_id, tpl in sorted(_shipment_templates(session.game.gamedata).items(), key=lambda kv: kv[1].sort_order):
        s = _shipment_state(state, def_id, start)
        sh = _build_shipment(session.public_id, tpl, s, start, period)
        if hidden := sum(session.player.level < lv for lv in _levelled_slots(session.game.gamedata).get(def_id, ())):
            del sh.items[-hidden:]
        if def_id == TOKEN_EXCHANGE:
            # SHIPMENT_LOCATION_SHARD_SHOP_LOCKED: needs a 7-star character
            sh.is_locked = not any(u.rarity >= MAX_RARITY for u in session.player.unit_inventory)
        out.append(sh)
    from arcane_server.handlers import events

    for ex in events.tower_exchanges(session, now):
        # a tower event's exchange: open while the tower is, restocked TOWER_EXCHANGE_RESTOCKS times a run (purchases
        # reset at each restock), gone when the tower closes
        stock, stock_end = ex.stock(now)
        key = events.run_key(stock)  # game time: survives a game speed change
        s = _shipment_state(state, ex.template.def_id, key)
        sh = _build_shipment(session.public_id, ex.template, s, key, 0)
        sh.reset_timestamp, sh.occasion_expire_timestamp = stock_end, ex.end
        for idx, it in enumerate(sh.items):
            it.is_locked = idx in ex.locked
            if not it.is_locked:
                it.locked_key = ""
        out.append(sh)
    return out, state, start + period


def _find_slot(shipments: list[pb.Shipment], slot_id: str) -> tuple[pb.Shipment, int]:
    for sh in shipments:
        for idx, it in enumerate(sh.items):
            if it.id == slot_id:
                return sh, idx
    raise RpcError(pb.NOT_FOUND, f"no shipment item {slot_id}")


def _slot_pack(session: Session, sh: pb.Shipment, idx: int) -> loot.Table | None:
    """Refuses a slot that can't be bought; the drop table of the store pack it sells (None: it sells an item). A
    pack without contents is not sold: paying for it would grant nothing (exchange_pack_problems keeps the served
    ones filled)."""
    slot = sh.items[idx]
    if slot.purchased:
        raise RpcError(pb.BAD_REQUEST, f"shipment item {slot.id} already purchased")
    if slot.is_locked or sh.is_locked:
        raise RpcError(pb.BAD_REQUEST, f"shipment item {slot.id} is locked")
    if not slot.HasField("store_item"):
        return None
    table = pack_table(session.game, slot.store_item)
    if not any(s.options for s in table):
        raise RpcError(pb.BAD_REQUEST, f"shipment item {slot.id}: store item {slot.store_item.id} has no contents")
    return table


def _buy_slot(session: Session, sh: pb.Shipment, idx: int, state: dict, delta: pb.InventoryDelta) -> None:
    slot = sh.items[idx]
    table = _slot_pack(session, sh, idx)
    _pay(session.player, delta, [(slot.cost.item_id, slot.cost.count)])
    if table is not None:
        _grant(session, delta, loot.roll(table, random.Random()), cards=True)
    else:
        _grant(session, delta, [(slot.item.item_id, slot.item.count)])
    state["shipments"][str(sh.def_id)]["purchased"].append(idx)
    slot.purchased = True


@rpc("shipments", pb.ShipmentsRequest)
async def shipments(session: Session, req: pb.ShipmentsRequest) -> pb.ShipmentsResponse:
    ships, state, reset = _shipments(session)
    _save_state(session.game, session.public_id, state)
    session.player.shipment_reset_timestamp = reset
    session.save()
    return pb.ShipmentsResponse(shipments=ships, shipment_reset_timestamp=reset)


@rpc("buy_shipment_item", pb.BuyShipmentItemRequest)
async def buy_shipment_item(session: Session, req: pb.BuyShipmentItemRequest) -> pb.BuyShipmentItemResponse:
    ships, state, _ = _shipments(session)
    sh, idx = _find_slot(ships, req.shipment_item_id)
    res = pb.BuyShipmentItemResponse()
    _buy_slot(session, sh, idx, state, res.inventory_delta)
    _save_state(session.game, session.public_id, state)
    record_activity(session, "exchange_purchase")
    session.save()
    return res


@rpc("buy_all_shipment_items", pb.BuyAllShipmentItemsRequest)
async def buy_all_shipment_items(session: Session, req: pb.BuyAllShipmentItemsRequest) -> pb.BuyAllShipmentItemsResponse:
    ships, state, _ = _shipments(session)
    sh = next((s for s in ships if s.def_id == req.shipment_def_id), None)
    if sh is None:
        raise RpcError(pb.NOT_FOUND, f"no shipment {req.shipment_def_id}")
    if not sh.allow_vip_buy_all:
        raise RpcError(pb.BAD_REQUEST, f"shipment {sh.def_id} has no buy-all")
    todo = [i for i, it in enumerate(sh.items) if not it.purchased and not it.is_locked]
    total: dict[int, int] = {}
    for i in todo:
        c = sh.items[i].cost
        total[c.item_id] = total.get(c.item_id, 0) + c.count
    for item_id, count in total.items():  # all or nothing
        if item_count(session.player, item_id) < count:
            raise RpcError(pb.BAD_REQUEST, f"not enough of item {item_id} to buy all")
    for i in todo:
        _slot_pack(session, sh, i)
    res = pb.BuyAllShipmentItemsResponse()
    for i in todo:
        _buy_slot(session, sh, i, state, res.inventory_delta)
    _save_state(session.game, session.public_id, state)
    if todo:
        record_activity(session, "exchange_purchase", len(todo))
    session.save()
    return res


@rpc("refresh_shipment", pb.RefreshShipmentRequest)
async def refresh_shipment(session: Session, req: pb.RefreshShipmentRequest) -> pb.RefreshShipmentResponse:
    ships, state, _ = _shipments(session)
    sh = next((s for s in ships if s.def_id == req.shipment_def_id), None)
    if sh is None:
        raise RpcError(pb.NOT_FOUND, f"no shipment {req.shipment_def_id}")
    if not sh.allow_refresh:
        raise RpcError(pb.BAD_REQUEST, f"shipment {sh.def_id} can't be refreshed")
    res = pb.RefreshShipmentResponse()
    if req.use_free_club_support:
        clubs.claim_support(session, pb.CLUB_SUPPORT_REQUEST_SHIPMENT_REFRESH)
    else:
        _pay(session.player, res.inventory_delta, [(sh.refresh_cost.item_id, sh.refresh_cost.count)])
    s = state["shipments"][str(sh.def_id)]
    s["gen"] += 1
    s["purchased"] = []
    period = _refresh_period(session.game)
    res.refreshed_shipment.CopyFrom(
        _build_shipment(session.public_id, _shipment_templates(session.game.gamedata)[sh.def_id], s, s["period"], period)
    )
    _save_state(session.game, session.public_id, state)
    session.save()
    return res


# --- gem exchange --------------------------------------------------------------------------------


def gems_for_currency(game: Game, currency_item_id: int, amount: int) -> int:
    """Gem price of `amount` of a currency, computed as the client shows it: the first constants.gemToCurrencyConversions
    rate of the item whose range holds `amount` (max 0 = open-ended), else the item's own gemConvertCost; then
    float32 scale x float32 amount, truncated, at least 1."""
    conv = game.gamedata.single("constants").get("gemToCurrencyConversions") or {}
    entry = next((e for e in conv.get("currencyItems", []) if int(e["item"]) == currency_item_id), None)
    if entry is not None:
        rate = next((r for r in entry.get("rates", []) if amount >= r.get("currencyRangeMin", 0)
                     and (r.get("currencyRangeMax", 0) == 0 or amount <= r.get("currencyRangeMax", 0))), None)
        scale = rate and rate.get("gemToCurrencyScale", 0.0)
    else:
        scale = game.gamedata.by_id("inventoryItem").get(currency_item_id, {}).get("gemConvertCost", 0.0)
    if not scale or scale <= 0:
        raise RpcError(pb.BAD_REQUEST, f"item {currency_item_id} can't be bought with gems")
    return max(1, int(f32(f32(scale) * f32(amount))))


@rpc("convert_gems_to_currency", pb.ConvertGemsToCurrencyRequest)
async def convert_gems_to_currency(session: Session, req: pb.ConvertGemsToCurrencyRequest) -> pb.ConvertGemsToCurrencyResponse:
    """The buy-the-difference popup (every "not enough gold / XP / potions" path: ability and promote ingredients,
    gear, store, LTA potions). `currency_cost` is the FULL cost of what the player wants (what the client sends), while
    the popup shows and prices the part they lack, cost - owned. So the player pays for and gets cost - owned, at the
    price the popup showed."""
    missing = int(req.currency_cost) - item_count(session.player, req.currency_item_id)
    if missing <= 0:
        raise RpcError(pb.BAD_REQUEST, "nothing missing: the player owns the cost")
    gem_item = int((session.game.gamedata.single("constants").get("gemToCurrencyConversions") or {}).get("gemInventoryItem") or GEMS)
    gems = gems_for_currency(session.game, req.currency_item_id, missing)
    res = pb.ConvertGemsToCurrencyResponse()
    _pay(session.player, res.delta, [(gem_item, gems)])
    _grant(session, res.delta, [(req.currency_item_id, missing)])
    session.save()
    return res


# --- misc store RPCs -----------------------------------------------------------------------------


@rpc("stamp_status", pb.StampStatuRequest)
async def stamp_status(session: Session, req: pb.StampStatuRequest) -> pb.StampStatusResponse:
    from arcane_server.handlers import stamps  # the stamp cards (own module)

    res = pb.StampStatusResponse()
    if (progress := stamps.status(session)) is not None:
        res.stamp_progress.CopyFrom(progress)
    return res



def _register_quest_mail() -> None:
    from arcane_server.handlers import feature_mail

    # The limited-time daily quest mails over the windows of the 2023-24 calendar (the anniversary quests "March 10 -
    # 31", the Pixar Fest ones "September 10 - 19", the Winter Daily Quests from December 1 all month long), every
    # year. Those quest sets are not served (only DAILY_QUESTS above): only the mail.
    feature_mail.register_dated("daily_quests", (
        feature_mail.Dated(content_data.client_key("anniversary_quests_mail"), (3, 10), (3, 31)),
        feature_mail.Dated("INBOX_EVENT_202309_PIXARFEST_QUESTS", (9, 10), (9, 19)),
        feature_mail.Dated("INBOX_EVENT_202012_WINTERDAILYQUEST", (12, 1), (12, 31)),
    ))


_register_quest_mail()
