"""Home screen and its feature tiles.

Covers the `home` aggregate RPC and its `home_*` siblings, daily/scheduled events (AEventService),
Towers of Endurance (ATowerService), the monthly daily-login calendar and gamedata `dailyReward` tracks,
plus "nothing here" answers for KOTH, PvP and club calls (this is a solo, offline server).

Time model: one game day = the player's local calendar day (`arcane_server.clock.day_start` / `day_end`). Every time-dependent answer is
derived from the current time, never replayed from a recording.

Contracts with other areas (looked up at call time, so each area stays independent):
- `home_store`, `home_inbox`, `home_player_activity`: if another module registers that RPC, `home`
  delegates to it. Otherwise: store -> wraps the `store` RPC (or the content store as a last resort),
  inbox -> the `count_unread_inbox_messages` RPC (or 0), activity -> derived from `player.activities`.
- Events (handlers/events.py) own daily/scheduled event content and per-player event state; home builds
  `daily_events` / `scheduled_events` / `home_daily_events` / `home_scheduled_events` from it, and routes
  tower-event ids in `tower` / `tower_status` / `refresh_tower` to it. Towers of Endurance state and battles
  are in events.py too (one tower engine for both kinds of tower).
"""

from __future__ import annotations

import sqlite3
from calendar import monthrange
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import cache
from typing import Awaitable, Callable

from google.protobuf.message import Message

from arcane_server import content_data, clock, live_content
from arcane_server.inventory import grant_item, item_count
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import REGISTRY, RpcError, Session, rpc
from arcane_server.rpc_catalog import CATALOG

DAY = 86400
# How long the client may cache a home tile that can change at any moment (inbox, store, ...).
SHORT_CACHE_S = 300


from arcane_server import game as g  # noqa: E402
from arcane_server import streak  # noqa: E402
from arcane_server.clock import current_timezone, day_end, day_start, local_day  # noqa: E402


def _now() -> int:
    return clock.now()


def _delta(rewards: list[pb.ItemCount] | list[tuple[int, int]], session: Session) -> pb.InventoryDelta:
    """Grant rewards (ItemCount or (id, count)) to the session's player and return the delta the client expects
    (granted amounts; player XP through campaign.grant_xp_into: levels up, player_level_up)."""
    from arcane_server.handlers.campaign import XP_ITEM, grant_xp_into  # (campaign imports this module)

    delta = pb.InventoryDelta()
    for r in rewards:
        item_id, count = (r.item_id, r.count) if isinstance(r, pb.ItemCount) else r
        if count <= 0:
            continue
        if item_id == XP_ITEM:
            grant_xp_into(session.game.gamedata, session.player, count, delta, _now())
            continue
        grant_item(session.player, item_id, count)
        delta.items.add(id=item_id, count=count)
    return delta


# --- events ----------------------------------------------------------------------------------
# Daily and scheduled events (definitions, rotation, per-player status) live in handlers/events.py;
# the home tiles below are built from the same functions as get_daily_events / get_scheduled_events.

from arcane_server.handlers import events as events_mod  # noqa: E402
from arcane_server.handlers.events import (  # noqa: E402,F401  (re-exported for callers/tests)
    daily_events,
    event_status,
    today_daily_events as _today_daily_events,
)


# --- Towers of Endurance ----------------------------------------------------------------------
# Definition, per-player map state, battles, restarts and auto win live in
# handlers/events.py, which shares one tower engine between the standard tower and tower events.

STANDARD_TOWER_ID = events_mod.STANDARD_TOWER_ID


# --- monthly daily-login calendar -------------------------------------------------------------
# One claim per day; the n-th claim of a calendar month grants that month's calendar reward n. The calendars are the
# original's, each named for its theme (content/home/monthly_login_calendars.json "calendars"); GENERAL is the
# November 2020 one (content/home/daily_login_calendar.json). Every year each month serves one of the calendars of its
# month ("months", one a year in turn; a month without one: GENERAL), fitted to the month's length (`_fit`; the client
# draws one cell per reward). An outfit calendar (its last day is the outfit's tokens) is served only to a player who
# does not own that outfit yet; an owner gets "if_outfit_owned"'s calendar instead. The client asks for the calendar
# every time its popup opens (get_daily_login) and titles it with the player's month.

LOGIN_CALENDAR_ID = 807740430305654
GENERAL = "general"
GOLD, LOYALTY_COIN = 13, 6490301028561825


@cache
def _calendar_doc() -> dict:
    return content_data.doc("home/monthly_login_calendars.json")


@cache
def _calendar_bytes() -> dict[str, bytes]:
    out = {k: content_data.parse(c, pb.DailyLogin).SerializeToString() for k, c in _calendar_doc()["calendars"].items()}
    out[GENERAL] = content_data.message("home/daily_login_calendar.json", "calendar", pb.DailyLogin).SerializeToString()
    return out


def calendar_keys() -> frozenset[str]:
    """Every calendar a month can serve ("YYYY-MM": the month it ran)."""
    return frozenset(_calendar_bytes())


def month_calendar(year: int, month: int) -> str:
    """The calendar `month` of `year` serves to a player without its outfit."""
    keys = _calendar_doc()["months"].get(str(month))
    return keys[year % len(keys)] if keys else GENERAL  # a month with two: the first in even years


def outfit_alternative(key: str) -> str | None:
    """The calendar an owner of `key`'s outfit gets instead, None for a calendar without an outfit."""
    return _calendar_doc()["if_outfit_owned"].get(key)


def outfit_token(key: str) -> tuple[int, int]:
    """(outfit token, tokens the calendar gives: the unlock amount) of an outfit calendar."""
    rewards = pb.DailyLogin.FromString(_calendar_bytes()[key]).rewards
    token = rewards[-1].item_id
    return token, sum(r.count for r in rewards if r.item_id == token)


def owns_outfit(player: pb.Player, key: str) -> bool:
    token, unlock = outfit_token(key)
    return item_count(player, token) >= unlock


def _fit(rewards: list[pb.ItemCount], days: int) -> list[pb.ItemCount]:
    """A calendar for a month of `days` days. The original's 31-day months add a Loyalty Coin before the last day
    (2022-03: day 29 gold 15,000, day 30 Loyalty Coin, day 31 the last reward); a shorter month keeps the last four
    days (the last token, the 30 gems, gold 15,000, the last reward) and drops the days before them (no February
    calendar is in any source: an estimate)."""
    if len(rewards) < days:
        return rewards[:-1] + [pb.ItemCount(item_id=LOYALTY_COIN, count=1)] * (days - len(rewards)) + rewards[-1:]
    if len(rewards) > days:
        return rewards[:days - 4] + rewards[-4:]
    return rewards


def login_calendar(key: str, days: int | None = None) -> pb.DailyLogin:
    """The calendar `key` as served (fitted to a month of `days` days when given)."""
    cal = pb.DailyLogin.FromString(_calendar_bytes()[key])
    if days is not None:
        fitted = _fit(list(cal.rewards), days)
        del cal.rewards[:]
        cal.rewards.extend(fitted)
    cal.vip_multiplier = VIP_LOGIN_MULTIPLIER
    cal.can_claim_rva_bonus = True
    cal.rva_multiplier = RVA_LOGIN_MULTIPLIER
    return cal


def calendar_mail(key: str) -> tuple[str, str] | None:
    """(subject key, body key) of the inbox mail announcing calendar `key` all its month, None without one."""
    keys = _calendar_doc()["mail"].get(key)
    return (keys[0], keys[1]) if keys else None


def calendar_mails() -> list[tuple[str, str]]:
    return [(k[0], k[1]) for k in _calendar_doc()["mail"].values()]


def calendar_key_for(player: pb.Player | None, year: int, month: int) -> str:
    """The calendar `player` gets in `month` of `year` (None: the one for a player without its outfit)."""
    key = month_calendar(year, month)
    alt = outfit_alternative(key)
    return alt if alt and player is not None and owns_outfit(player, key) else key


# Since 2023-10-04 the VIP card triples the Login Calendar rewards (in 2020 it doubled them).
VIP_LOGIN_MULTIPLIER = 3


# The rewarded-video double for everyone else (claim_daily_login_bonus): the client
# offers WATCH VIDEO on today's claimed day only if the calendar says can_claim_rva_bonus (the 2020 calendar: off, x0);
# it shows rva_multiplier on the button. It never counts this bonus in the DAILY LOGIN badge (only VIP's).
RVA_LOGIN_MULTIPLIER = 2


def game_month(ts: int) -> tuple[int, int]:
    """(year, month) of the game month `ts` falls in (the requesting player's timezone)."""
    local = local_day(ts, current_timezone())[2]
    return local.year, local.month


def month_window(ts: int) -> tuple[int, int]:
    """(begin, end exclusive) of the game month `ts` falls in (the requesting player's timezone)."""
    local = local_day(ts, current_timezone())[2]
    first = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (first + timedelta(days=32)).replace(day=1)
    return int(first.timestamp()), int(datetime(nxt.year, nxt.month, 1, tzinfo=first.tzinfo).timestamp())


def month_days(ts: int) -> int:
    """Days of the game month `ts` falls in: the slots of its calendar."""
    return monthrange(*game_month(ts))[1]


_SCHEMA = "CREATE TABLE IF NOT EXISTS daily_login_month (public_id TEXT PRIMARY KEY, month TEXT NOT NULL, key TEXT NOT NULL)"
_READY: dict[int, sqlite3.Connection] = {}


def _conn(game: g.Game) -> sqlite3.Connection:
    conn = game.db.conn
    if _READY.get(id(conn)) is not conn:
        conn.execute(_SCHEMA)
        _READY[id(conn)] = conn
    return conn


def calendar_key_at(session: Session, ts: int) -> str:
    """The calendar the player gets in the game month `ts` falls in: chosen the first time it is asked for in that
    month and kept all month (an outfit bought mid-month does not swap the calendar under the days claimed)."""
    year, month = game_month(ts)
    tag = f"{year:04d}-{month:02d}"
    conn = _conn(session.game)
    row = conn.execute("SELECT month, key FROM daily_login_month WHERE public_id=?", (session.public_id,)).fetchone()
    if row and row[0] == tag and row[1] in calendar_keys():
        return row[1]
    key = calendar_key_for(session.player, year, month)
    conn.execute("INSERT INTO daily_login_month(public_id, month, key) VALUES (?,?,?) ON CONFLICT(public_id) DO "
                 "UPDATE SET month=excluded.month, key=excluded.key", (session.public_id, tag, key))
    return key


def calendar_at(session: Session, ts: int) -> pb.DailyLogin:
    """The player's calendar of the game month `ts` falls in (the requesting player's timezone)."""
    return login_calendar(calendar_key_at(session, ts), month_days(ts))


def calendar_finished(player: pb.Player, now: int) -> bool:
    """Every slot of this month's calendar is claimed: nothing to collect until the next month."""
    st = player.daily_login_status
    last = st.today_bonus_eligibility_timestamp
    return st.days_claimed_this_month >= month_days(now) and not (last and game_month(last) != game_month(now))


def roll_daily_login(player: pb.Player, now: int) -> None:
    """Bring `player.daily_login_status` to the current day (idempotent).

    The last claim time is `today_bonus_eligibility_timestamp` (set on every claim). A new day clears
    today's flags; a new month restarts the calendar. `starting_day_today` is the 1-based calendar day
    today's claim is (or was) for.

    Every calendar has a slot for each day of its month (`_fit`), so a player can always claim today's (the 31st
    of a 30-slot calendar was unclaimable and popped up on every HOME).

    With every slot claimed before the month is over (an import into a new install, whose calendar starts the month
    again, keeps the days claimed), there is nothing left to claim: today counts as claimed, bonus included. The game
    opens the calendar on every HOME, and badges it, while today is not claimed.
    """
    st = player.daily_login_status
    last = st.today_bonus_eligibility_timestamp
    if last and game_month(last) != game_month(now):
        st.days_claimed_this_month = 0
    if st.today_claimed and day_start(last) != day_start(now):
        st.today_claimed = False
        st.today_bonus_granted = False
    if not st.today_claimed and st.days_claimed_this_month >= month_days(now):
        st.today_claimed = st.today_bonus_granted = True
        st.starting_day_today = st.days_claimed_this_month
    if not st.today_claimed:
        st.starting_day_today = st.days_claimed_this_month + 1
    st.definition_id = LOGIN_CALENDAR_ID


# --- gamedata dailyReward tracks (D7 login tabs) ------------------------------------------------
# A track becomes available when bought in the store (PURCHASABLE: store grants a `player.daily_rewards`
# entry) or is free (OCCASIONAL). Each claim grants tiers[tier].rewards[reward_index], advances the
# index and locks the track for 24 hours.


def _daily_reward_entry(player: pb.Player, reward_id: int, create: bool) -> pb.DailyReward | None:
    for r in player.daily_rewards:
        if r.reward_id == reward_id:
            return r
    if player.daily_reward.reward_id == reward_id:
        return player.daily_reward
    return player.daily_rewards.add(reward_id=reward_id) if create else None


# --- home sections ----------------------------------------------------------------------------

Builder = Callable[[Session, Message, int], Awaitable[Message | None]]


@dataclass(frozen=True)
class Section:
    request_field: str
    response_field: str
    cache_field: str
    build: Builder
    # cache lifetime: "short" (SHORT_CACHE_S) or "day" (until the next day boundary)
    ttl: str = "short"


async def _b_daily_events(session: Session, req: Message, now: int) -> Message:
    served = daily_events(now)
    events_mod.unlock_served(session, served, now)  # tiers + statuses the client needs (events.unlock_served)
    return pb.GetDailyEventsResponse(daily_events=served)


async def _b_scheduled_events(session: Session, req: Message, now: int) -> Message:
    return events_mod.scheduled_events_response(session, now)


async def _b_tower(session: Session, req: pb.TowerRequest, now: int) -> Message:
    """Towers of Endurance, plus active tower events when asked for by id."""
    ids = set(req.towers_def_ids)
    std = events_mod.standard_tower(session)
    res = pb.TowerResponse(towers=[std] if not ids or std.def_id in ids else [])
    if ids:
        res.towers.extend(events_mod.event_towers(session, ids, now))
    return res


async def _b_tower_status(session: Session, req: pb.TowerStatusRequest, now: int) -> Message:
    ids = list(req.towers)
    res = pb.TowerStatusResponse(statuses=events_mod.standard_tower_statuses(session, ids))
    res.statuses.extend(events_mod.tower_event_statuses(session, ids, now))
    return res


async def _b_none(session: Session, req: Message, now: int) -> None:
    """Feature unavailable on a solo server (no club, no KOTH ladder): leave the tile out, as for
    players without access."""
    return None


async def _unread_inbox(session: Session) -> int:
    spec = REGISTRY.get("count_unread_inbox_messages")
    if spec is None:
        return 0
    res = await spec.handler(session, pb.InboxUnreadCountRequest())
    return int(res.count)


async def _b_inbox_unread_count(session: Session, req: Message, now: int) -> Message:
    return pb.InboxUnreadCountResponse(count=await _unread_inbox(session))


async def _b_home_daily_events(session: Session, req: Message, now: int) -> Message:
    today = _today_daily_events(now)
    available = sum(event_status(session.player, e, now).battles_remaining for e in today)
    return pb.HomeDailyEventsResponse(
        available_battles=available, total_battles=sum(e.battle_limit for e in today)
    )


async def _b_home_scheduled_events(session: Session, req: Message, now: int) -> Message:
    return events_mod.home_scheduled_events_response(session, now)


async def _b_home_tower_status(session: Session, req: Message, now: int) -> Message:
    return events_mod.home_tower_status(session)


async def _b_home_club_invites(session: Session, req: Message, now: int) -> Message:
    return pb.HomeClubInvitesResponse()


async def _b_home_store(session: Session, req: Message, now: int) -> Message:
    spec = REGISTRY["store"]
    from arcane_server.handlers.inbox_store import available_free_items

    res = pb.HomeStoreResponse(next_free_item_timestamp=session.player.next_free_store_item_timestamp)
    res.store.CopyFrom(await spec.handler(session, pb.StoreRequest()))
    res.num_available_free_items = available_free_items(res.store, now)
    return res


async def _b_home_inbox(session: Session, req: Message, now: int) -> Message:
    return pb.HomeInboxResponse(unread_count=await _unread_inbox(session))


async def _b_home_player_activity(session: Session, req: Message, now: int) -> Message:
    """Daily-activity stars: progress of the DAILY_COMPLETE_ALL activity, if the player has one."""
    for a in session.player.activities:
        if a.type == pb.DAILY_COMPLETE_ALL:
            return pb.HomePlayerActivityResponse(star_count=a.current_value, star_total=a.required_value)
    return pb.HomePlayerActivityResponse()


async def _b_home_showcase(session: Session, req: Message, now: int) -> Message:
    return pb.HomeShowcaseResponse()


async def _b_home_pvp(session: Session, req: Message, now: int) -> Message:
    return live_content.home_pvp(now)


async def _b_home_friends(session: Session, req: Message, now: int) -> Message:
    return pb.HomeFriendsResponse()


async def _b_home_battle_select(session: Session, req: Message, now: int) -> Message:
    """Campaigns with today's bonus loot (as the client expects: bonus_loot_game_mode_ids = campaign ids, with the
    end) and the running Summoner Showdown round (own area); no modifiers."""
    from arcane_server.handlers import summoner_showdown
    from arcane_server.handlers.campaign import bonus_campaigns

    ids, end = bonus_campaigns(session.game.gamedata, now)
    return pb.HomeBattleSelectResponse(
        bonus_loot_game_mode_ids=ids, bonus_loot_expire_timestamp=end,
        limited_time_arena_expire_timestamp=summoner_showdown.battle_select_expiry(session, now))


async def _b_home_raid_definitions(session: Session, req: Message, now: int) -> Message:
    return pb.HomeRaidDefinitionsResponse()


async def _b_home_raid_statuses(session: Session, req: Message, now: int) -> Message:
    return pb.HomeRaidStatusesResponse()


async def _b_home_club_inventory(session: Session, req: Message, now: int) -> Message:
    return pb.HomeClubInventoryResponse()


async def _b_home_raid_pending_rewards(session: Session, req: Message, now: int) -> Message:
    return pb.HomeRaidPendingRewardsResponse()


async def _b_home_lta_status(session: Session, req: Message, now: int) -> Message:
    from arcane_server.handlers import summoner_showdown  # own area

    return pb.HomeLtaStatusResponse(lta_statuses=summoner_showdown.statuses(session, now))


async def _b_home_stamp_status(session: Session, req: Message, now: int) -> Message:
    from arcane_server.handlers import stamps  # the stamp cards (own module)

    res = pb.HomeStampStatusResponse()
    if (progress := stamps.status(session, now)) is not None:
        res.stamp_progress.CopyFrom(progress)
    return res


def _s(req: str, res: str | None = None, build: Builder = _b_none, ttl: str = "short", cache: str | None = None) -> Section:
    res = res or req
    return Section(req, res, cache or f"{res}_cache_settings", build, ttl)


# One entry per HomeRequest field (home_quest_status_request has no HomeResponse field).
SECTIONS: tuple[Section, ...] = (
    _s("daily_events", build=_b_daily_events, ttl="day"),
    _s("scheduled_events", build=_b_scheduled_events, ttl="rotation"),
    _s("tower", build=_b_tower, ttl="rotation"),
    _s("tower_status", build=_b_tower_status, ttl="rotation"),
    _s("club_dungeon_status"),
    _s("inbox_unread_count", build=_b_inbox_unread_count),
    _s("home_daily_events", build=_b_home_daily_events),
    _s("home_scheduled_events", build=_b_home_scheduled_events, ttl="rotation"),
    _s("home_tower_status", build=_b_home_tower_status),
    _s("home_club_dungeon_status"),
    _s("home_club_donations"),
    _s("home_club_invites", build=_b_home_club_invites),
    _s("home_store", build=_b_home_store),
    _s("home_inbox", build=_b_home_inbox),
    _s("home_player_activity", build=_b_home_player_activity),
    _s("home_showcase", build=_b_home_showcase),
    _s("home_koth"),
    _s("home_club_war"),
    _s("home_pvp", build=_b_home_pvp),
    _s("home_friends", build=_b_home_friends),
    _s("home_battle_select", build=_b_home_battle_select),
    _s("home_raid_definition_request", "home_raid_definitions_response", _b_home_raid_definitions),
    _s("home_raid_statuses_request", "home_raid_statuses_response", _b_home_raid_statuses),
    _s("home_club_inventory_request", "home_club_inventory_response", _b_home_club_inventory),
    _s("home_raid_pending_rewards_request", "home_raid_pending_rewards_response", _b_home_raid_pending_rewards),
    _s("home_lta_status_request", "home_lta_status_response", _b_home_lta_status),
    _s("home_stamp_status_request", "home_stamp_status_response", _b_home_stamp_status,
       cache="home_stamp_status_cache_settings"),
)

# Club-area tiles answered (empty) even for clubless players; the other club tiles (dungeon, donations,
# war) are left out for them, as measured on the device.
ALWAYS_ANSWERED_CLUB_TILES = {
    "home_raid_definition_request", "home_raid_statuses_request", "home_raid_pending_rewards_request",
    "home_club_inventory_request", "home_club_invites",
}

# Sections another area may own as a standalone RPC; `home` delegates to it when registered.
DELEGATED_RPCS = {"home_store", "home_inbox", "home_player_activity", "home_koth", "home_pvp",  # koth/pvp: handlers/pvp.py
                  "home_friends"}  # handlers/friends.py


def _cache_settings(section: Section, now: int, game) -> pb.CacheSettings:
    if section.ttl == "rotation":  # scheduled/tower events rotate (events.CALENDAR): expire at the next swap
        expire = min(day_end(now), events_mod.catalog(game).next_change(now))
    elif section.ttl == "day":
        expire = day_end(now)
    else:
        expire = now + SHORT_CACHE_S
    return pb.CacheSettings(expire_timestamp=expire, num_to_keep=1)


async def _build(section: Section, session: Session, sub_req: Message, now: int) -> Message | None:
    from arcane_server.handlers.clubs import HOME_TILES  # club/raid/war tiles are owned by the clubs area

    club_tile = HOME_TILES.get(section.request_field)
    if club_tile is not None:
        out = await club_tile(session, sub_req)
        if out is None and section.request_field in ALWAYS_ANSWERED_CLUB_TILES:  # clubless: empty tile
            out = type(getattr(pb.HomeResponse(), section.response_field))()
        return out
    spec = REGISTRY.get(section.request_field) if section.request_field in DELEGATED_RPCS else None
    if spec is not None:
        return await spec.handler(session, sub_req)
    return await section.build(session, sub_req, now)


@rpc("home", pb.HomeRequest)
async def home(session: Session, req: pb.HomeRequest) -> pb.HomeResponse:
    now = _now()
    roll_daily_login(session.player, now)
    roll_streaks(session, now)
    roll_login_calendars(session, now)
    from arcane_server.handlers import passport  # passholder season rotation / newly unlocked quest weeks

    passport.refresh(session)
    res = pb.HomeResponse()
    for section in SECTIONS:
        if not req.HasField(section.request_field):
            continue
        out = await _build(section, session, getattr(req, section.request_field), now)
        if out is None:
            continue
        getattr(res, section.response_field).CopyFrom(out)
        getattr(res, section.cache_field).CopyFrom(_cache_settings(section, now, session.game))
    return res


def _register_home_tile(rpc_name: str, section: Section) -> None:
    """Standalone `home_*` RPC answering exactly what the matching `home` section would."""
    req_type, res_type = getattr(pb, CATALOG[rpc_name][0]), getattr(pb, CATALOG[rpc_name][1])

    async def handler(session: Session, req: Message) -> Message:
        out = await _build(section, session, req, _now())
        return out if out is not None else res_type()

    handler.__name__ = rpc_name
    rpc(rpc_name, req_type)(handler)


# Standalone home_* RPCs, except the delegated ones (owned by their areas when implemented).
_HOME_TILE_RPCS = {
    "home_battle_select": "home_battle_select",
    "home_club_donations": "home_club_donations",
    "home_club_dungeon_status": "home_club_dungeon_status",
    "home_club_inventory": "home_club_inventory_request",
    "home_club_invites": "home_club_invites",
    "home_club_war": "home_club_war",
    "home_daily_events": "home_daily_events",
    "home_get_raid_statuses": "home_raid_statuses_request",
    "home_lta_statuses": "home_lta_status_request",
    "home_raid_pending_rewards": "home_raid_pending_rewards_request",
    "home_scheduled_events": "home_scheduled_events",
    "home_showcase": "home_showcase",
    "home_stamp_status": "home_stamp_status_request",
    "home_tower_status": "home_tower_status",
}
_SECTION_BY_REQUEST = {s.request_field: s for s in SECTIONS}
for _name, _field in _HOME_TILE_RPCS.items():
    _register_home_tile(_name, _SECTION_BY_REQUEST[_field])


# Event RPCs (get_daily_events, get_scheduled_events, get_event_status, event battles, ...): handlers/events.py


# --- towers (ATowerService) -------------------------------------------------------------------


@rpc("tower", pb.TowerRequest)
async def tower(session: Session, req: pb.TowerRequest) -> pb.TowerResponse:
    return await _b_tower(session, req, _now())


@rpc("tower_status", pb.TowerStatusRequest)
async def tower_status_rpc(session: Session, req: pb.TowerStatusRequest) -> pb.TowerStatusResponse:
    return await _b_tower_status(session, req, _now())


@rpc("refresh_tower", pb.RefreshTowerRequest)
async def refresh_tower(session: Session, req: pb.RefreshTowerRequest) -> pb.RefreshTowerResponse:
    """Restart (standard tower: the map, once per day; tower events: every map of the event, any time), see
    events.restart_tower."""
    events_mod.restart_tower(session, req.id, _now())
    session.save()
    return pb.RefreshTowerResponse()


# --- daily login calendar (APlayerService) ----------------------------------------------------


@rpc("get_daily_login", pb.GetDailyLoginRequest)
async def get_daily_login(session: Session, req: pb.GetDailyLoginRequest) -> pb.GetDailyLoginResponse:
    now = _now()
    roll_daily_login(session.player, now)
    session.save()
    return pb.GetDailyLoginResponse(data=calendar_at(session, now))


@rpc("claim_daily_login", pb.ClaimDailyLoginRequest)
async def claim_daily_login(session: Session, req: pb.ClaimDailyLoginRequest) -> pb.ClaimDailyLoginResponse:
    now = _now()
    player = session.player
    roll_daily_login(player, now)
    st = player.daily_login_status
    if st.today_claimed:
        raise RpcError(pb.BAD_REQUEST, "daily login already claimed today")
    rewards = calendar_at(session, now).rewards
    if st.days_claimed_this_month >= len(rewards):
        raise RpcError(pb.BAD_REQUEST, "daily login calendar finished for this month")
    delta = _delta([rewards[st.days_claimed_this_month]], session)
    st.days_claimed_this_month += 1
    st.today_claimed = True
    st.today_bonus_eligibility_timestamp = now
    from arcane_server.handlers.inbox_store import record_activity

    record_activity(session, "daily_login")  # daily quest "Collect Daily Check-in Reward"
    session.save()
    return pb.ClaimDailyLoginResponse(inventory_delta=delta, today_bonus_eligibility_time=now)


def buyable_expired_login_day(player: pb.Player, now: int) -> int:
    """The calendar day (1-based) the client offers to buy back, or 0: as the client decides it, only
    the first unclaimed day (days_claimed_this_month + 1), if it is not today's slot (starting_day_today: today's
    claim comes first) and has passed (<= today's day of the month). Later missed days wait their turn. Missed days
    count from the 1st of the month, also for an account created mid-month (the client draws them so)."""
    st = player.daily_login_status
    day = int(st.days_claimed_this_month) + 1
    today = local_day(now, current_timezone())[2].day
    return day if day != st.starting_day_today and day <= min(today, month_days(now)) else 0


@rpc("buy_expired_daily_login", pb.BuyExpiredDailyLoginRequest)
async def buy_expired_daily_login(session: Session, req: pb.BuyExpiredDailyLoginRequest) -> pb.BuyExpiredDailyLoginResponse:
    """Buy back one missed check-in day: pay constants.dailyLoginExpiredBuybackCost (50 gems) and claim the next
    calendar reward, as if that day had been claimed."""
    now = _now()
    player = session.player
    roll_daily_login(player, now)
    st = player.daily_login_status
    if not buyable_expired_login_day(player, now):
        raise RpcError(pb.BAD_REQUEST, "no missed check-in day to buy back")
    rewards = calendar_at(session, now).rewards
    if st.days_claimed_this_month >= len(rewards):
        raise RpcError(pb.BAD_REQUEST, "daily login calendar finished for this month")
    cost = session.game.gamedata.single("constants").get("dailyLoginExpiredBuybackCost") or {"itemId": 31, "count": 50}
    from arcane_server.inventory import consume_item

    consume_item(player, int(cost["itemId"]), int(cost["count"]))
    delta = _delta([rewards[st.days_claimed_this_month]], session)
    delta.items.add(id=int(cost["itemId"]), count=-int(cost["count"]))
    st.days_claimed_this_month += 1
    session.save()
    return pb.BuyExpiredDailyLoginResponse(inventory_delta=delta)


@rpc("claim_daily_login_bonus", pb.ClaimDailyLoginBonusRequest)
async def claim_daily_login_bonus(session: Session, req: pb.ClaimDailyLoginBonusRequest) -> pb.ClaimDailyLoginBonusResponse:
    """Once per day after today's claim: VIP players (a VIP card, arcane_server.vip) get today's reward
    (vip_multiplier - 1) more times (x3 in total, since 2023-10); everyone else gets it once more after a
    rewarded video (double; the patched client plays none)."""
    now = _now()
    player = session.player
    roll_daily_login(player, now)
    st = player.daily_login_status
    if not st.today_claimed:
        raise RpcError(pb.BAD_REQUEST, "claim today's daily login first")
    if st.today_bonus_granted:
        raise RpcError(pb.BAD_REQUEST, "daily login bonus already claimed today")
    cal = calendar_at(session, now)
    day = st.days_claimed_this_month - 1
    if not 0 <= day < len(cal.rewards):
        raise RpcError(pb.BAD_REQUEST, "no daily login reward to double")
    extra = max(1, cal.vip_multiplier - 1) if g.is_vip(player, now) else 1  # VIP x3; otherwise double (ad)
    reward = cal.rewards[day]
    delta = _delta([pb.ItemCount(item_id=reward.item_id, count=reward.count * extra)], session)
    st.today_bonus_granted = True
    session.save()
    return pb.ClaimDailyLoginBonusResponse(inventory_delta=delta, validated=True)


def roll_streaks(session: Session, now: int) -> None:
    """Count today's login for the streak calendars (arcane_server.streak)."""
    streak.roll(session.game, session.public_id, session.player, now)


def roll_login_calendars(session: Session, now: int) -> None:
    """The limited-time login calendars on offer as previews in player.daily_rewards (handlers/login_calendars.py)."""
    from arcane_server.handlers import login_calendars

    if login_calendars.roll(session, now):
        session.save()


@rpc("claim_streak_reward", pb.ClaimStreakRewardRequest)
async def claim_streak_reward(session: Session, req: pb.ClaimStreakRewardRequest) -> pb.ClaimStreakRewardResponse:
    now = _now()
    player = session.player
    roll_streaks(session, now)
    try:
        entry, reward = streak.claim(session.game.gamedata, player, int(req.streak_type), int(req.reward_index))
    except ValueError as e:
        raise RpcError(pb.BAD_REQUEST, str(e)) from None
    delta = _delta([(int(reward["itemId"]), int(reward["count"]))], session)
    session.save()
    out = pb.StreakReward()
    out.CopyFrom(entry)
    return pb.ClaimStreakRewardResponse(inventory_delta=delta, streak_reward=out)


@rpc("claim_daily_reward", pb.DailyRewardClaimRequest)
async def claim_daily_reward(session: Session, req: pb.DailyRewardClaimRequest) -> pb.DailyRewardClaimResponse:
    now = _now()
    player = session.player
    definition = session.game.gamedata.by_id("dailyReward").get(req.reward_id)
    if definition is None:
        raise RpcError(pb.NOT_FOUND, f"unknown daily reward {req.reward_id}")
    entry = _daily_reward_entry(player, req.reward_id, create=definition.get("type") == "OCCASIONAL")
    if entry is None or entry.is_preview:  # a preview: on offer in the store, not taken yet (login_calendars.py)
        raise RpcError(pb.BAD_REQUEST, f"daily reward {req.reward_id} is not available to this player")
    tiers = definition.get("tiers") or []
    if req.tier_index != entry.tier_index or req.tier_index >= len(tiers):
        raise RpcError(pb.BAD_REQUEST, f"wrong tier {req.tier_index} (player is on {entry.tier_index})")
    rewards = tiers[req.tier_index].get("rewards") or []
    if entry.completed or req.reward_index != entry.reward_index or req.reward_index >= len(rewards):
        raise RpcError(pb.BAD_REQUEST, f"wrong reward index {req.reward_index} (next is {entry.reward_index})")
    if entry.reset_time > now:
        raise RpcError(pb.BAD_REQUEST, "daily reward already claimed today")
    r = rewards[req.reward_index]
    delta = _delta([(int(r["itemId"]), int(r["count"]))], session)
    from arcane_server.handlers import login_calendars

    entry.reward_index += 1
    entry.completed = entry.reward_index >= len(rewards)
    entry.reset_time = login_calendars.FINISHED_RESET_TIME if entry.completed else now + DAY
    session.save()
    res = pb.DailyRewardClaimResponse(inventory_delta=delta)
    res.daily_reward.CopyFrom(entry)
    return res


# --- store carousel ---------------------------------------------------------------------------


@rpc("get_carousel_items", pb.CarouselItemsRequest)
async def get_carousel_items(session: Session, req: pb.CarouselItemsRequest) -> pb.CarouselItemsResponse:
    # The game answered with an empty carousel; an operator's cards (content/live/carousel.json) besides it.
    return pb.CarouselItemsResponse(custom_items=live_content.carousel_items(clock.now()))
