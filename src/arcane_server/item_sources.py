"""Every way the server grants an item, over a game-time range: one list of reward systems (SOURCES).

Each source asks its own area's code what that area hands out and when (as schedule.py does for the news page), and
answers with `Grant`s: which item, how many per take (the guaranteed least and the most), when it can be earned
(game time), how often (`takes`: times per occurrence, 0 = again and again while it runs), any gate (a pass track, a
rank) and the FIND row the client can show it as (`rows`; none for the systems the client's FIND cannot show:
leaderboard contests, login / streak calendars, stamp cards, mail, festivals' gifts ...).

Users: item_find (the FIND popup: the grants running now, personalised there with the player's store limits and
open exchange slots) and tests/test_item_sources.py (every obtainable character can be unlocked within two years of
the schedule). One list, so FIND and the test never disagree with what the server grants.

Registration (tests/test_item_sources.py): every kind of schedule.KINDS names the item source that grants it
(`FOR_KIND`, or `NO_ITEMS_KINDS` with the reason), and every module of arcane_server.handlers names the sources it
grants through (`MODULES`, or `NO_ITEMS_MODULES` with the reason). A new reward system adds its source here.
"""

from __future__ import annotations

import json
import weakref
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from calendar import monthrange
from datetime import UTC, date, datetime, timedelta
from functools import cache
from itertools import chain
from typing import TYPE_CHECKING, Any

from arcane_server import clock, content_data, schedule
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game

from arcane_server.gamedata import Gamedata

DAY = 86400
WEEK = 7 * DAY

# FIND rows (ItemFindResponse fields). A row's key: campaigns (campaign, map, node, battle); campaigns_with_map_rewards
# (campaign,); daily_events / scheduled_events (event content id, tier index); tower_events / towers (tower id, map id,
# name); shipments (shipment def id,); store_items (store item id,); raids (raid id, tier); player_activity_locations
# (activity type,); pvp_pack (pack asset,); the flags none.
FIND_FIELDS = frozenset({
    "campaigns", "campaigns_with_map_rewards", "daily_events", "scheduled_events", "tower_events", "towers",
    "shipments", "store_items", "raids", "player_activity_locations", "pvp_pack",
    "club_dungeon", "expeditions", "club_war", "arena", "koth", "passport_season_level_rewards",
})


@dataclass(frozen=True)
class Row:
    """A row of the FIND popup."""

    field: str  # FIND_FIELDS
    key: tuple = ()


# The activity types a FIND row opens on the client (measured on the device): achievements, the
# daily quests, the passholder quests; a row of any other type does nothing when tapped, so none is made.
ACTIVITY_ROW_TYPES = frozenset({
    pb.LIFETIME_PLAYER_ACTIVITY, pb.DAILY_PLAYER_ACTIVITY, pb.DAILY_COMPLETE_ALL, pb.DAILY_WATCH_AD_PLAYER_ACTIVITY,
    pb.SEASONAL_PLAYER_ACTIVITY, pb.SEASONAL_FREE_PLAYER_ACTIVITY,
})


def activity_rows(activity_type: int) -> tuple[Row, ...]:
    return (Row("player_activity_locations", (activity_type,)),) if activity_type in ACTIVITY_ROW_TYPES else ()


@dataclass(frozen=True)
class Grant:
    system: str  # SOURCES key
    item: int  # inventory item id, or a unit id (a pack that unlocks the character itself)
    least: int  # guaranteed per take (0: by chance only)
    most: int  # most per take
    begin: int  # game time it can first be earned
    end: int  # game time, exclusive
    takes: int = 1  # times per occurrence; 0 = again and again while it runs
    rows: tuple[Row, ...] = ()
    gate: str = ""  # what it takes besides playing: a pass track, a rank, a purchase

    def running(self, now: int) -> bool:
        return self.begin <= now < self.end


Source = Callable[["Game", int, int], Iterable[Grant]]


def _ranges(system: str, ranges: Iterable[pb.ItemCountRange], begin: int, end: int, takes: int,
            rows: tuple[Row, ...] = (), gate: str = "", tags: tuple[int, ...] | None = None) -> Iterator[Grant]:
    for r in ranges:
        if r.count_max > 0 and not r.vip_exclusive and (tags is None or r.loot_tag in tags):
            yield Grant(system, r.item_id, r.count_min if r.guaranteed else 0, r.count_max, begin, end, takes, rows, gate)


def _pairs(system: str, pairs: Iterable[tuple[int, int]], begin: int, end: int, takes: int = 1,
           rows: tuple[Row, ...] = (), gate: str = "") -> Iterator[Grant]:
    for item, n in pairs:
        if item and n > 0:
            yield Grant(system, int(item), int(n), int(n), begin, end, takes, rows, gate)


def _pack(game: "Game", system: str, it: pb.StoreItem, begin: int, end: int, takes: int, rows: tuple[Row, ...],
          gate: str = "") -> Iterator[Grant]:
    """What opening store item `it` can give (its drop table, inbox_store.pack_table): a fixed slot is guaranteed."""
    for item, least, most in _pack_contents(game, it):
        yield Grant(system, item, least, most, begin, end, takes, rows, gate)


_PACKS: "weakref.WeakKeyDictionary[Gamedata, dict[bytes, tuple[tuple[int, int, int], ...]]]" = \
    weakref.WeakKeyDictionary()


def _pack_contents(game: "Game", it: pb.StoreItem) -> tuple[tuple[int, int, int], ...]:
    """(item, least, most) of a pack's drop table, kept per gamedata and pack (FIND asks on every tap)."""
    from arcane_server.handlers import inbox_store

    packs = _PACKS.setdefault(game.gamedata, {})
    key = it.SerializeToString(deterministic=True)
    if (got := packs.get(key)) is None:
        out = []
        for slot in inbox_store.pack_table(game, it):
            items = {o.item_id for o in slot.options}
            if slot.chance >= 1.0 and len(items) == 1:
                lo = min(o.lo for o in slot.options)
                hi = max(o.hi for o in slot.options)
                if hi > 0:
                    out.append((next(iter(items)), lo, hi))
            else:
                out += [(o.item_id, 0, o.hi) for o in slot.options if o.hi > 0]
        got = packs[key] = tuple(out)
    return got


def _ranked(system: str, bands: list[Iterable[tuple[int, int]]], begin: int, end: int, takes: int,
            rows: tuple[Row, ...] = ()) -> Iterator[Grant]:
    """Rank rewards: `bands` from the best rank to the lowest. Every item of any band at its highest count; at least
    what the lowest band pays (0 when it pays none of it): the lowest band is what playing at all earns."""
    if not bands:
        return
    parsed = [dict(b) for b in bands]
    high: dict[int, int] = {}
    for d in parsed:
        for item, n in d.items():
            if item and n > 0:
                high[int(item)] = max(high.get(int(item), 0), int(n))
    low = {int(k): int(v) for k, v in parsed[-1].items()}
    for item, n in high.items():
        yield Grant(system, item, min(low.get(item, 0), n), n, begin, end, takes, rows, "rank")


def _takes(it: pb.StoreItem) -> int:
    """Purchases of a store item per occurrence: its lifetime limit, else 0 (limits that reset: again and again)."""
    lifetime = [d.remaining_purchases for d in it.purchase_limits.purchase_data
                if d.granularity == pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY]
    return min(lifetime) if lifetime else 0


def _days(lo: int, hi: int, tz: str) -> Iterator[date]:
    d, last = datetime.fromtimestamp(lo, clock.zone(tz)).date(), datetime.fromtimestamp(hi, clock.zone(tz)).date()
    while d <= last:
        yield d
        d += timedelta(days=1)


# --- campaign ---------------------------------------------------------------------------------------------------------

CAMPAIGN_TAGS = (pb.NONE_aa8b, pb.FIRST_TIME_REWARD)  # the loot tags campaign.roll_loot grants


@cache
def _campaign_battles(gd: "Gamedata") -> tuple[tuple[tuple[int, int, int, int], tuple[pb.ItemCountRange, ...]], ...]:
    """Every campaign battle (but the tutorial's) with its loot (static: campaign loot never changes)."""
    from arcane_server.handlers import campaign

    tutorial = int((gd.single("constants").get("tutorialBattle") or {}).get("campaign", 0))
    out = []
    for cid, c in gd.by_id("campaign").items():
        if cid == tutorial:
            continue
        for mi, m in enumerate(c.get("maps") or []):
            for ni, n in enumerate(m.get("nodes") or []):
                for bi in range(len(n.get("battles") or [])):
                    ident = (cid, mi, ni, bi)
                    out.append((ident, tuple(campaign.node_loot(gd, ident))))
    return tuple(out)


def campaign_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Every campaign battle's loot (campaign.node_loot): the regular drops again and again, the first-time reward
    once."""
    for ident, loot in _campaign_battles(game.gamedata):
        rows = (Row("campaigns", ident),)
        yield from _ranges("campaign", loot, lo, hi, 0, rows, tags=(pb.NONE_aa8b,))
        yield from _ranges("campaign", loot, lo, hi, 1, rows, tags=(pb.FIRST_TIME_REWARD,))


def map_chest_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The campaign maps' reward chests (map_chests.py): once each, one choice of rewards."""
    for c in content_data.doc("campaigns/map_chests.json")["chests"]:
        rows = (Row("campaigns_with_map_rewards", (int(c["campaign"]),)),)
        for choice in c["choices"]:
            yield from _pairs("map_chests", ((int(r["id"]), int(r["count"])) for r in choice["rewards"]), lo, hi, 1,
                              rows, "one choice")


def tutorial_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The tutorial battle, tutorial quest (MAGICAL BEGINNINGS), and starting account avatar (once per account)."""
    from arcane_server import game as game_mod
    from arcane_server import tutorial

    yield from _pairs("tutorial", tutorial.TUTORIAL_BATTLE_REWARDS, lo, hi)
    yield from _pairs("tutorial", tutorial.TUTORIAL_ACTIVITY_REWARDS, lo, hi)
    yield from _pairs("tutorial", ((pin, 1) for pin in game_mod.STARTER_PINS), lo, hi)


# --- events -----------------------------------------------------------------------------------------------------------

EVENT_LOOT_TAGS = (pb.NONE_aa8b, pb.FIRST_TIME_REWARD)


def _tier_grants(system: str, e: pb.Event, field: str, begin: int, end: int,
                 include_once: bool = True) -> Iterator[Grant]:
    """An event's tiers: battle loot again and again, first-time loot and the reward chest once, persistent loot up
    to its goal once a run (events._event_loot). Pass `include_once=False` on subsequent windows of non-resetting
    events (lifetime_progress_event / is_permanent) whose progress never resets."""
    for ti, tier in enumerate(e.tiers):
        rows = (Row(field, (e.content_id, tier.id.tier_index if tier.HasField("id") else ti)),)
        loot = tier.battle_node.possible_reward_ranges
        yield from _ranges(system, loot, begin, end, 0, rows, tags=(pb.NONE_aa8b,))
        if not include_once:
            continue
        yield from _ranges(system, loot, begin, end, 1, rows, tags=(pb.FIRST_TIME_REWARD,))
        goals = {r.item_id: r.count_max for r in loot if r.loot_tag == pb.PERSISTENT_GOAL}
        for r in loot:
            if r.loot_tag == pb.PERSISTENT_LOOT and r.count_max > 0 and goals.get(r.item_id, 0) > 0:
                n = goals[r.item_id]
                yield Grant(system, r.item_id, n, n, begin, end, 1, rows)
        yield from _ranges(system, tier.reward_chest.possible_rewards, begin, end, 1, rows, tags=EVENT_LOOT_TAGS)


def daily_events_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Summoner Challenges (events.daily_events): every game day's."""
    from arcane_server.handlers import events

    days = (hi - lo) // DAY + 2
    for e in events.daily_events(lo, days=days):
        if e.end_timestamp >= lo and e.begin_timestamp < hi:
            yield from _tier_grants("daily_events", e, "daily_events", e.begin_timestamp, e.end_timestamp + 1)


def _event_windows(game: "Game", lo: int, hi: int) -> Iterator[Any]:
    from arcane_server.handlers import events

    cat = events.catalog(game)
    seen = set()
    t = lo
    while t < hi:
        for w in cat.windows(t):
            key = (w.group_id, w.begin)
            if key not in seen:
                seen.add(key)
                yield w
        t = max(t + 1, cat.next_change(t))


def events_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Scheduled and one-time events (events.Catalog windows): their tiers while their group runs.
    Non-resetting events (events._resets_per_window == False) only award one-time rewards once across the range."""
    from arcane_server.handlers import events

    cat = events.catalog(game)
    seen_once: set[int] = set()
    for w in _event_windows(game, lo, hi):
        for e in cat.events.values():
            if e.event_group_id == w.group_id:
                resets = events._resets_per_window(e)
                include_once = resets or e.content_id not in seen_once
                if not resets:
                    seen_once.add(e.content_id)
                yield from _tier_grants("events", e, "scheduled_events", w.begin, w.end + 1, include_once=include_once)


def tower_events_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Tower events while they run: each floor's loot and each map's progression rewards once a run, the milestone
    rewards (personal and club) once a run, and the tower exchange (restocked during the run)."""
    from arcane_server.handlers import events

    cat = events.catalog(game)
    for w in _event_windows(game, lo, hi):
        for t in cat.tower_events.values():
            if t.event_group_id != w.group_id or (tdef := cat.tower_defs.get(t.content_id)) is None:
                continue
            begin, end = w.begin, w.end + 1
            names = {(m.id.tower_id, m.id.map_id): m.name for m in t.maps}
            all_rows = []
            for m in tdef.maps:
                rows = (Row("tower_events", (m.id.tower_id, m.id.map_id,
                                             names.get((m.id.tower_id, m.id.map_id)) or m.name_key)),)
                all_rows += rows
                for n in m.nodes:
                    yield from _ranges("tower_events", n.battle_data.possible_reward_ranges, begin, end, 1, rows,
                                       tags=CAMPAIGN_TAGS)
                yield from _ranges("tower_events", m.progression_rewards, begin, end, 1, rows)
            if (table := cat.milestones.get(t.milestone_reward_table_id)) is not None:
                for r in table.personal_rewards:
                    yield from _ranges("tower_events", r.items, begin, end, 1, tuple(all_rows), "milestone")
                for r in table.club_rewards:
                    yield from _ranges("tower_events", r.items, begin, end, 1, tuple(all_rows), "club milestone")
            if (ex := cat.exchanges.get(t.shipment_def_id)) is not None:
                yield from _shipment(game, "tower_events", ex, begin, end)


def towers_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Towers of Endurance (always on, a map restarts daily): floor loot and map progression rewards."""
    from arcane_server.handlers import events

    tower = events.catalog(game).tower_defs.get(events.STANDARD_TOWER_ID)
    for m in tower.maps if tower is not None else ():
        rows = (Row("towers", (m.id.tower_id, m.id.map_id, m.name_key)),)
        for n in m.nodes:
            yield from _ranges("towers", n.battle_data.possible_reward_ranges, lo, hi, 0, rows, tags=CAMPAIGN_TAGS)
        yield from _ranges("towers", m.progression_rewards, lo, hi, 0, rows)


# --- exchanges and the store ------------------------------------------------------------------------------------------


def _shipment(game: "Game", system: str, sh: pb.Shipment, begin: int, end: int) -> Iterator[Grant]:
    rows = (Row("shipments", (sh.def_id,)),)
    for slot in sh.items:
        if slot.HasField("store_item"):
            yield from _pack(game, system, slot.store_item, begin, end, 0, rows)
        elif slot.item.item_id and slot.item.count > 0:
            yield Grant(system, slot.item.item_id, slot.item.count, slot.item.count, begin, end, 0, rows)


def shipments_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The exchanges (inbox_store: the content's and the raid exchanges), restocked every refresh period."""
    from arcane_server.handlers import inbox_store

    for sh in inbox_store._shipment_templates(game.gamedata).values():
        yield from _shipment(game, "shipments", sh, lo, hi)


def _store_gate(it: pb.StoreItem) -> str:
    """Gems (31) and real-money IAPs are purchase-gated; event/loyalty/grand/passholder coins and free chests are free."""
    if it.iap_product_id_ios or it.iap_product_id_android:
        return "purchase"
    return "purchase" if it.HasField("cost") and it.cost.item_id == 31 else ""


def store_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The store's packs (inbox_store): always, an event's packs while its event runs."""
    from arcane_server.handlers import inbox_store

    rules = inbox_store.rules_of(game)
    groups = inbox_store._event_groups()
    windows: dict[int, list[tuple[int, int]]] = {}
    if groups:
        for w in _event_windows(game, lo, hi):
            windows.setdefault(w.group_id, []).append((w.begin, w.end + 1))
    for it in inbox_store._store_index(rules).values():
        rows = (Row("store_items", (it.id,)),)
        gate = _store_gate(it)
        spans = windows.get(groups[it.id], []) if it.id in groups else [(lo, hi)]
        for begin, end in spans:
            yield from _pack(game, "store", it, begin, end, _takes(it), rows, gate)


def special_offers_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The rotating special offers (special_offers.py): each appearance's limit."""
    from arcane_server.handlers import special_offers as so

    t = game.settings.toggles
    first, last = so.current_index(lo, t) - t.special_offer_slots, so.current_index(hi, t)
    offers = so.offers()
    stride = so._stride(t)
    for n in range(max(0, first), last + 1):
        start = so.EPOCH + n * stride
        end = start + t.special_offer_duration_s
        if end <= lo or start >= hi:
            continue
        o = offers[n % len(offers)]
        yield from _pack(game, "special_offers", o.item, start, end, o.limit or 0, (Row("store_items", (o.item.id,)),),
                         "purchase")


def mystic_leap_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Mystic Leap bundles while on sale (mystic_leap.py): each unlocks its characters (player level 70)."""
    from arcane_server.handlers import mystic_leap as ml

    y0, y1 = (datetime.fromtimestamp(t, clock.zone(ml.TZ)).year for t in (lo, hi))
    for year in range(y0 - 1, y1 + 1):
        for sale in ml.SALES:
            start, end = ml.sale_window(year, sale)
            if end <= lo or start >= hi:
                continue
            for b in ml.BUNDLES:
                yield from _pairs("mystic_leap", ((u, 1) for u in b.units), start, end, 1,
                                  (Row("store_items", (b.id,)),), "purchase, player level 70")


def sorcery_surge_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Sorcery Surge packs (sorcery_surge.py): lifetime packs, once each; SS I packs unlock their squads."""
    from arcane_server.handlers import sorcery_surge as ss

    for p in ss.PACKS:
        rows = (Row("store_items", (p.id,)),)
        gate = f"purchase, player level {ss.UNLOCK_LEVEL[p.series]}"
        yield from _pairs("sorcery_surge", p.grants, lo, hi, 1, rows, gate)
        yield from _pairs("sorcery_surge", ((u, 1) for u in p.units), lo, hi, 1, rows, gate)


def festivals_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Festival packs while on sale (bought with the festival's coins), and the festival / celebration bonus items in
    expedition chests while that bonus runs (festivals.py)."""
    from arcane_server.handlers import festivals

    seen: set[tuple[str, int]] = set()
    for d in _days(lo, hi, festivals.TZ):
        t = int(datetime(d.year, d.month, d.day, 12, tzinfo=clock.zone(festivals.TZ)).timestamp())
        if (w := festivals.store_window(t)) is not None and ("store", w[1]) not in seen:
            seen.add(("store", w[1]))
            f, begin, end = w
            for p in f.packs:
                yield from _pack(game, "festivals", festivals._item(f, p, end), begin, end, 0,
                                 (Row("store_items", (p.id,)),), "festival coins")
        if (w := festivals.expedition_window(t)) is not None and ("expedition", w[1]) not in seen:
            seen.add(("expedition", w[1]))
            f, begin, end = w
            rows = (Row("expeditions"),)
            if isinstance(f, festivals.TokenBonus):
                yield from _pairs("festivals", f.boss + f.chamber, begin, end, 0, rows)
            else:
                yield from _pairs("festivals", ((f.coin, festivals.BOSS_COINS), (f.coin, festivals.CHEST_COINS)),
                                  begin, end, 0, rows)


def login_calendars_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Limited-time login calendars (login_calendars.py): bought (or free) during the sale, every reward claimed."""
    from arcane_server.handlers import login_calendars as lc

    for s in lc.sales_between(lo, hi):
        rewards = [(int(r["itemId"]), int(r.get("count", 0))) for r in lc._rewards(game.gamedata, s.calendar)]
        yield from _pairs("login_calendars", rewards, s.begin, s.end, s.calendar.limit, (), "calendar")


def stamps_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Stamp cards (stamps.py): each card of a month once, its slots' item, special slots and chest."""
    from arcane_server.handlers import stamps

    cat = stamps.catalog(game)
    t = lo
    while t < hi:
        _key, begin, end = stamps.period(t)
        month = datetime.fromtimestamp(begin, clock.zone(stamps.TZ)).month
        for card in cat.months.get(month) or ():
            yield from _pairs("stamps", ((card.cumulative_item, card.total_tokens),), begin, end, 1, (), "stamps")
            for store_id in [s.reward for s in card.slots if s.reward] + [card.chest]:
                if (it := stamps.reward_item(game, store_id)) is not None:
                    yield from _pack(game, "stamps", it, begin, end, 1, (), "stamps")
        t = max(t + 1, end)


# --- raids, clubs -----------------------------------------------------------------------------------------------------


def raids_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Raids (always open): each tier's reward chest (raids.tier_rewards) and the raid XP of its battles; the raid
    milestones once a raid season (raid_milestones.py)."""
    from arcane_server.handlers import raid_milestones, raids

    for info in sorted(raids.RAIDS.values(), key=lambda r: r.sort_order):
        all_rows = tuple(Row("raids", (info.id, tier)) for tier in range(info.tiers))
        for tier, row in enumerate(all_rows):
            for item, n in raids.tier_rewards(info, tier):
                if n > 0:
                    yield Grant("raids", item, 0, n, lo, hi, 0, (row,))
            if info.milestone_xp:
                yield Grant("raids", info.milestone_xp, 1, 1, lo, hi, 0, (row,))
        if info.heroic_trophy:
            yield Grant("raids", info.heroic_trophy, 1, 1, lo, hi, 1, (all_rows[-1],))
        t = lo
        while t < hi:
            _key, begin, end = raid_milestones.season_of(t)
            for _need, items, _image in raid_milestones.milestones(info):
                yield from _pairs("raids", items, begin, end, 1, all_rows, "club milestone")
            t = max(t + 1, end)


def club_dungeon_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The club dungeon (club_dungeon.py): its reward groups and the nodes' loss loot."""
    from arcane_server.handlers import club_dungeon

    rows = (Row("club_dungeon"),)
    for g in club_dungeon._template().reward_groups:
        for r in g.rewards:
            if r.count:
                yield Grant("club_dungeon", r.item_id, 0, r.count, lo, hi, 0, rows)
    for _, _, node in club_dungeon._nodes():
        yield from _ranges("club_dungeon", node.battle_data.possible_reward_ranges, lo, hi, 0, rows, tags=(pb.FOR_LOSS,))


def expeditions_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Club Expeditions (expeditions.py): every difficulty's floor chests and floor rewards, the club milestones and
    the milestone points, each expedition season."""
    from arcane_server.handlers import expeditions as ex

    rows = (Row("expeditions"),)
    t = lo
    while t < hi:
        _k, begin, end = ex.season_of(game, t)
        for d in range(len(ex.TIERS)):
            for f in range(ex.NUM_FLOORS):
                for item, n in ex.chest_rewards(d, f) + ex.floor_rewards(d, f):
                    if n > 0:
                        yield Grant("expeditions", item, 0, n, begin, end, 1, rows)
        for _need, items, _image in ex.CLUB_MILESTONES_T9:
            yield from _pairs("expeditions", items, begin, end, 1, rows, "club milestone")
        yield Grant("expeditions", ex.MILESTONE_ITEM, 1, 1, begin, end, 0, rows)
        t = max(t + 1, end)
    yield Grant("expeditions", ex.DEFAULT_ENERGY_ITEM, 1, 1, lo, hi, 0, rows)


def club_war_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Club Conquest chests (club_war.CHESTS, and the gear of every power tier), each war (schedule.club_war_source;
    always on: the whole range)."""
    from arcane_server.handlers import club_war

    most: dict[int, int] = {}
    gear = [club_war.gear_materials(game.gamedata, tier) for tier in range(len(club_war.POWER_TIERS))]
    for item, n in chain(*club_war.CHESTS.values(), *gear):
        most[item] = max(most.get(item, 0), n)
    wars = [(it.begin, it.end) for it in schedule.club_war_source(game, lo, hi)] or [(lo, hi)]
    for begin, end in wars:
        for item, n in most.items():
            yield Grant("club_war", item, 0, n, begin, end, 1, (Row("club_war"),), "place")


def club_quests_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Club Quests (club_quests.py): club coins for yesterday's completed quests, every day."""
    from arcane_server.handlers import club_quests

    for q in club_quests.QUESTS:
        for _need, coins in q.tiers:
            yield Grant("club_quests", club_quests.CLUB_COINS, coins, coins, lo, hi, 0)


def club_requests_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Club item requests (clubs.request_club_item): any donatable item, from the club members."""
    from arcane_server.handlers import clubs

    for i in game.gamedata.table("inventoryItem"):
        if i.get("canBeDonated"):
            yield Grant("club_requests", int(i["id"]), 0, clubs.ITEM_REQUEST_CAPACITY, lo, hi, 0, (), "club members")


# --- PvP --------------------------------------------------------------------------------------------------------------


def arena_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """PvP seasons (pvp.py): each season's league rewards, weekly and at the season's end (top league at most, the
    lowest league at least)."""
    from arcane_server.handlers import pvp

    order = [int(r["id"]) for r in sorted(game.gamedata.table("pvpRank"), key=lambda r: -int(r.get("minScore", 0)))]
    rows = (Row("arena"),)
    yield Grant("arena", pvp.PVP_TROPHY, 0, 1, lo, hi, 1, rows, "rank")
    i = pvp.season_index(lo)
    while True:
        begin, end = pvp.season_bounds(i)
        if begin >= hi:
            return
        weeks = max(1, (end - begin) // WEEK)
        by_rank = {int(rr.get("rankId", 0)): rr for rr in pvp.season_row(game.gamedata, i).get("rankRewards") or []}
        for key, n in (("weeklyRewards", weeks), ("sesasonalRewards", 1)):
            bands = [[(int(x["itemId"]), int(x.get("count", 0))) for x in by_rank.get(r, {}).get(key) or []]
                     for r in order]
            yield from _ranked("arena", bands, begin, end, n, rows)
        i += 1


def koth_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The Sorcerer's Tournament (pvp.py): the daily payout by bracket."""
    from arcane_server.handlers import pvp

    yield from _ranked("koth", list(pvp.KOTH_PAYOUT), lo, hi, (hi - lo) // DAY + 1, (Row("koth"),))
    yield Grant("koth", pvp.KOTH_TROPHY, 0, 1, lo, hi, 1, (Row("koth"),), "rank")


def pvp_pack_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The daily Arena Pack and its Friendly Brawls twin (handlers/arena_pack.py), one of each a day: what they hold
    changes with the PvP season and an arena takeover (live_content.py), so one grant set per stretch between those."""
    from arcane_server import live_content
    from arcane_server.handlers import arena_pack, pvp

    cuts = {lo, hi}
    i = pvp.season_index(lo)
    while (start := pvp.season_bounds(i)[0]) < hi:
        cuts.add(max(start, lo))
        i += 1
    for tk in live_content.takeovers():
        cuts.update(t for t in (tk.begin, tk.end) if lo < t < hi)
    points = sorted(cuts)
    for a, b in zip(points, points[1:]):
        days = -(-(b - a) // DAY)
        row = (Row("pvp_pack", (arena_pack.art(a),)),)
        for _ in arena_pack.KINDS:
            yield from _pairs("pvp_pack", arena_pack.contents(game.gamedata, a), a, b, days, row)


def showdown_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Summoner Showdown (summoner_showdown.py): round and season milestones and rank rewards."""
    from arcane_server.handlers import summoner_showdown as ss

    seasons: set[int] = set()
    for r in ss.rounds_between(game.settings.toggles, lo, hi):
        for _need, items in ss.ROUND_MILESTONES:
            yield from _pairs("showdown", items, r.start, r.end, 1, (), "milestone")
        yield from _ranked("showdown", [items for _rank, items in ss.ROUND_RANK_REWARDS], r.start, r.end, 1)
        if r.season_index not in seasons:
            seasons.add(r.season_index)
            for _need, items in ss.SEASON_MILESTONES:
                yield from _pairs("showdown", items, r.start, r.end, 1, (), "milestone")
            yield from _ranked("showdown", [items for _rank, items in ss.SEASON_RANK_REWARDS], r.start, r.end, 1)


def contests_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Leaderboard contests (leaderboards.py): the contest group's rank rewards, every milestone and the contest
    quest, each run."""
    from arcane_server.handlers import leaderboards as lb

    for r in lb.runs_between(game, lo, hi):
        # the contest group's bands: every participant of a group is ranked in one (GROUP_SIZE > the last band)
        bands = [lb.rank_reward(game, r.kind, "personal", rank) for rank in lb.GROUP_BANDS]
        yield from _ranked("contests", bands, r.start, r.end, 1)
        for i in range(len(lb.MILESTONES)):
            yield from _pairs("contests", lb._milestone_items(i), r.start, r.end, 1, (), "milestone")
        quest = lb.quest_activity(game, r, 0)
        yield from _pairs("contests", ((x.id, x.count) for x in quest.rewards), r.start, r.end, 1,
                          activity_rows(quest.type))


# --- passport, quests, logins, mail -----------------------------------------------------------------------------------


def passport_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Passholder seasons (passport.py): every tier reward of the season running (free / Gold / Platinum track), and
    the season XP of its weekly quests."""
    from arcane_server.handlers import passport

    for slot in passport._slots_from(passport.catalog(game), lo):
        if slot.begin >= hi:
            return
        rows = (Row("passport_season_level_rewards"),)
        yield from _pairs("passport", ((passport.GOLD_FRAME, 1),), slot.begin, slot.end + 1, 1, rows, "gold pass")
        if slot.season.platinum_item:
            yield from _pairs("passport", ((passport.PLATINUM_FRAME, 1),), slot.begin, slot.end + 1, 1, rows,
                              "platinum pass")
        for level in slot.season.rewards[1:]:
            for track, items in zip(("free", "gold pass", "platinum pass"), level):
                yield from _pairs("passport", items, slot.begin, slot.end + 1, 1, rows, track if track != "free" else "")
        for w, week in enumerate(slot.season.weeks):
            for i, q in enumerate(week):
                a = passport._activity(slot, w, i, q)
                yield from _pairs("passport", ((x.id, x.count) for x in a.rewards), slot.week_start(w), slot.end + 1,
                                  1, activity_rows(a.type),
                                  "" if a.type == pb.SEASONAL_FREE_PLAYER_ACTIVITY else "gold pass")


def daily_quests_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Daily quests (inbox_store) every day, and the achievements (live_content) once."""
    from arcane_server import live_content
    from arcane_server.handlers import inbox_store

    def acts(a: pb.PlayerActivity, takes: int) -> Iterator[Grant]:
        rows = activity_rows(a.type)
        rewards = list(a.rewards) + [r for c in a.reward_choices for r in c.rewards]
        yield from _pairs("daily_quests", ((r.id, r.count) for r in rewards), lo, hi, takes, rows)

    levels = (game.gamedata.single("constants").get("playerLevelTable") or {}).get("levels") or [{}]
    seen = set()
    for level in (1, len(levels) - 1):
        for a in inbox_store._daily_activities(lo, level):
            key = (a.definition_id, tuple((r.id, r.count) for r in a.rewards))
            if key not in seen:
                seen.add(key)
                yield from acts(a, 0)
    for _key, a in live_content.achievements():
        yield from acts(a, 1)


def lifetime_quests_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Built-in lifetime quests (content/home/lifetime_quests.json): each stage claimed once per account."""
    from arcane_server import lifetime_quests

    rows = activity_rows(pb.LIFETIME_PLAYER_ACTIVITY)
    for stage in lifetime_quests.all_stages():
        a = stage.activity
        rewards = list(a.rewards) + [r for c in a.reward_choices for r in c.rewards]
        yield from _pairs("lifetime_quests", ((r.id, r.count) for r in rewards), lo, hi, 1, rows)


def daily_login_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """The monthly daily-login calendars (home.py): reward n on the n-th login of a game month, each month its own
    calendar (the one for a player without its outfit, and the owners' one)."""
    from arcane_server.handlers import home

    d = datetime.fromtimestamp(lo, UTC).date().replace(day=1)
    while (begin := int(datetime(d.year, d.month, 1, tzinfo=UTC).timestamp())) < hi:
        d0, d = d, (d + timedelta(days=32)).replace(day=1)
        end = int(datetime(d.year, d.month, 1, tzinfo=UTC).timestamp())
        year, month = d0.year, d0.month
        key = home.month_calendar(year, month)
        for k in filter(None, (key, home.outfit_alternative(key))):
            cal = home.login_calendar(k, monthrange(year, month)[1])
            yield from _pairs("daily_login", ((r.item_id, r.count) for r in cal.rewards), max(lo, begin), min(hi, end))


def streak_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Login streak calendars (streak.py): a streak takes the calendar of the day it starts; one full streak per
    calendar period (from the period's first day, and from the first day of the range)."""
    from arcane_server import streak

    seen: set[tuple[int, int]] = set()
    first = datetime.fromtimestamp(lo, UTC).date()
    for d in _days(lo, hi, "UTC"):
        if d != first and d.day not in (1, streak.PERIOD_START_DAY):
            continue
        for kind, definition in streak.active_definitions(datetime(d.year, d.month, d.day, 12)).items():
            period = d.year * 12 + d.month - (1 if kind == streak.REGULAR and d.day < streak.PERIOD_START_DAY else 0)
            if (kind, period) in seen:
                continue
            seen.add((kind, period))
            begin = int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())
            rewards = [(int(r["itemId"]), int(r.get("count", 0))) for r in streak.rewards(game.gamedata, definition)]
            yield from _pairs("streak", rewards, begin, begin + 30 * DAY, 1, (), "login streak")


def flash_gifts_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Flash gifts (flash_gifts.py) and gift drops (gift_drops.py) by mail."""
    from arcane_server.handlers import flash_gifts, gift_drops

    for d in _days(lo, hi, "America/Los_Angeles"):
        for x in flash_gifts.drops_on(d):
            yield from _pairs("flash_gifts", (x.gift,), x.at, x.at + game.settings.toggles.flash_gift_ttl_s, 1)
        for x in gift_drops.drops_on(d):
            yield from _pairs("flash_gifts", (x.gift,), x.at, x.until, 1)


def mail_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """One-off mail: the welcome gift (inbox_store) and the email sign-up reward (email_connect.py, when on)."""
    from arcane_server import email_connect
    from arcane_server.handlers import inbox_store

    yield from _pairs("mail", inbox_store.WELCOME_ATTACHMENTS, lo, hi)
    if game.settings.toggles.email_connect == "on":
        yield from _pairs("mail", ((email_connect._reward_item(game), 1),), lo, hi)


def friends_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Friends' daily gifts (friends.py)."""
    from arcane_server.handlers import friends

    item = friends._gift_item(game)
    yield Grant("friends", item, 0, friends._gift_cap(game, item) or 1, lo, hi, 0, (), "friends")


def showdown_store_source(game: "Game", lo: int, hi: int) -> Iterator[Grant]:
    """Summoner Showdown packs while their season's store is open (showdown_store.py): each character's tokens,
    showdown_store.PER_SEASON a season, Summoner Showdown's player level."""
    from arcane_server.handlers import showdown_store as sst
    from arcane_server.handlers import summoner_showdown as ss

    toggles = game.settings.toggles
    seen: set[int] = set()
    for r in ss.rounds_between(toggles, lo - ss.PREVIEW_S, hi + ss.PREVIEW_S):
        if r.season_index in seen:
            continue
        seen.add(r.season_index)
        start, end = ss.season_bounds(toggles, r.season_index)
        start -= ss.PREVIEW_S
        if end <= lo or start >= hi:
            continue
        for p in sst._season_packs(game, r.season_index, start):
            yield from _pairs("showdown_store", ((sst._token(game, p), sst.TOKENS),), start, end, sst.PER_SEASON,
                              (Row("store_items", (p.id,)),), f"purchase, player level {ss.UNLOCK_LEVEL}")


SOURCES: dict[str, Source] = {
    "campaign": campaign_source,
    "map_chests": map_chest_source,
    "tutorial": tutorial_source,
    "daily_events": daily_events_source,
    "events": events_source,
    "tower_events": tower_events_source,
    "towers": towers_source,
    "shipments": shipments_source,
    "store": store_source,
    "special_offers": special_offers_source,
    "mystic_leap": mystic_leap_source,
    "showdown_store": showdown_store_source,
    "sorcery_surge": sorcery_surge_source,
    "festivals": festivals_source,
    "login_calendars": login_calendars_source,
    "stamps": stamps_source,
    "raids": raids_source,
    "club_dungeon": club_dungeon_source,
    "expeditions": expeditions_source,
    "club_war": club_war_source,
    "club_quests": club_quests_source,
    "club_requests": club_requests_source,
    "arena": arena_source,
    "koth": koth_source,
    "pvp_pack": pvp_pack_source,
    "showdown": showdown_source,
    "contests": contests_source,
    "passport": passport_source,
    "daily_quests": daily_quests_source,
    "lifetime_quests": lifetime_quests_source,
    "daily_login": daily_login_source,
    "streak": streak_source,
    "flash_gifts": flash_gifts_source,
    "mail": mail_source,
    "friends": friends_source,
}

# schedule.KINDS -> the item source granting what that kind holds.
FOR_KIND: dict[str, str] = {
    "event": "events", "trial": "events", "permanent_event": "events", "tower": "tower_events",
    "contest": "contests", "daily": "daily_events", "showdown": "showdown", "pvp": "arena", "koth": "koth",
    "raid": "raids", "club_war": "club_war", "expedition": "expeditions", "festival_bonus": "festivals",
    "passport": "passport", "festival": "festivals", "flash_gift": "flash_gifts", "gift_drop": "flash_gifts",
    "special_offer": "special_offers", "mystic_leap": "mystic_leap", "login_calendar": "login_calendars",
    "stamp_card": "stamps",
}
NO_ITEMS_KINDS: dict[str, str] = {
    "bonus_loot": "multiplies the loot of campaign battles (campaign source); grants nothing of its own",
}

# arcane_server.handlers modules -> the item sources of what they grant.
MODULES: dict[str, tuple[str, ...]] = {
    "campaign": ("campaign", "map_chests", "tutorial"),
    "events": ("daily_events", "events", "tower_events", "towers"),
    "inbox_store": ("shipments", "store", "daily_quests", "lifetime_quests", "mail"),
    "special_offers": ("special_offers",),
    "mystic_leap": ("mystic_leap",),
    "showdown_store": ("showdown_store",),
    "sorcery_surge": ("sorcery_surge",),
    "festivals": ("festivals",),
    "login_calendars": ("login_calendars",),
    "stamps": ("stamps",),
    "raids": ("raids",),
    "raid_milestones": ("raids",),
    "tower_club": ("tower_events",),
    "club_dungeon": ("club_dungeon",),
    "expeditions": ("expeditions",),
    "club_war": ("club_war",),
    "club_quests": ("club_quests",),
    "clubs": ("club_requests",),
    "pvp": ("arena", "koth"),
    "arena_pack": ("pvp_pack",),
    "summoner_showdown": ("showdown",),
    "leaderboards": ("contests",),
    "passport": ("passport",),
    "home": ("daily_login", "streak"),
    "flash_gifts": ("flash_gifts",),
    "gift_drops": ("flash_gifts",),
    "friends": ("friends",),
}
NO_ITEMS_MODULES: dict[str, str] = {
    "__init__": "the handler registry",
    "boot": "boot RPCs: no rewards",
    "account": "redemption codes (admin-made, redemption.py) and energy refills bought with gems: no content rewards",
    "units": "spends items on upgrades; grants only the excess-token conversion of what another source gave",
    "social_pvp": "friendly brawls: no rewards of their own (refunds the bolster cost only; their daily pack: arena_pack)",
    "event_mail": "announcement mail without attachments",
    "store_mail": "announcement mail without attachments",
    "feature_mail": "the mail of other systems' rewards (raids, Club Conquest, calendars): granted by their sources",
    "item_find": "lists the sources; grants nothing",
}


def problems(game: "Game | None" = None) -> list[str]:
    """Startup check: every schedule kind and every handlers module says which item sources grant what it holds (or
    why nothing), and names only real sources; every source is named by a module."""
    import pkgutil

    from arcane_server import handlers

    out = []
    for kind in schedule.KINDS:
        if (kind in FOR_KIND) == (kind in NO_ITEMS_KINDS):
            out.append(f"schedule kind {kind!r}: name its item source in item_sources.FOR_KIND (the SOURCES entry "
                       f"granting what it holds), or say why it grants nothing in NO_ITEMS_KINDS")
    # (a frozen build whose importer cannot list the package lists nothing: its source tree was checked)
    found = {m.name for m in pkgutil.iter_modules(handlers.__path__)}
    modules = found | {"__init__"} if found else set(MODULES) | set(NO_ITEMS_MODULES)
    for name in sorted(modules):
        if (name in MODULES) == (name in NO_ITEMS_MODULES):
            out.append(f"handlers/{name}.py: list the item sources of what it grants in item_sources.MODULES (add a "
                       f"source to SOURCES for a new reward system, so FIND and tests/test_item_sources.py see it), "
                       f"or say why it grants nothing in NO_ITEMS_MODULES")
    named = set(FOR_KIND.values()) | {s for v in MODULES.values() for s in v}
    out += [f"item_sources: {s!r} is not a SOURCES entry" for s in sorted(named - set(SOURCES))]
    out += [f"item_sources: source {s!r} is not named by any handlers module (MODULES)" for s in
            sorted(set(SOURCES) - {s for v in MODULES.values() for s in v})]
    out += [f"item_sources: {k!r} is not a schedule kind" for k in sorted((set(FOR_KIND) | set(NO_ITEMS_KINDS)) -
                                                                          set(schedule.KINDS))]
    out += [f"item_sources: handlers/{m}.py does not exist" for m in sorted((set(MODULES) | set(NO_ITEMS_MODULES)) -
                                                                            modules)]
    return out


def grants(game: "Game", lo: int, hi: int, item: int | None = None,
           systems: Iterable[str] | None = None) -> list[Grant]:
    """Every grant that can be earned at some point of game time [lo, hi) (of `item` only, when given)."""
    out = []
    for name in systems if systems is not None else SOURCES:
        for g in SOURCES[name](game, lo, hi):
            if g.end > lo and g.begin < hi and (item is None or g.item == item):
                out.append(g)
    return out


def unlock_tokens(game: "Game", unit: dict[str, Any]) -> int:
    """Character tokens needed to unlock `unit` (handlers/units.promote_unit: the recipes up to its unlock rarity)."""
    gd = game.gamedata
    c = gd.single("constants")
    table = gd.by_id("unitPromotionTable").get(int(c.get("unitPromotionTableRef", 0))) or c.get("unitPromotionTable") or {}
    rarity = max(1, int(unit.get("unlockRarity", 1)))
    return sum(int(r["promotionMaterialCount"]) for r in table["rarityLevelRecipe"][1:rarity + 1])


@dataclass(frozen=True)
class Reach:
    """How a character can be unlocked over a range: the systems that farm its tokens again and again, those that
    grant the character itself, and the guaranteed tokens of everything else (sum over every take)."""

    unit: int
    need: int
    repeatable: tuple[str, ...]
    unit_itself: tuple[str, ...]
    guaranteed: dict[str, int]

    @property
    def ok(self) -> bool:
        return bool(self.repeatable or self.unit_itself) or sum(self.guaranteed.values()) >= self.need


def reach(game: "Game", unit: dict[str, Any], found: Iterable[Grant]) -> Reach:
    token, uid = int(unit["promotionMaterial"]), int(unit["id"])
    rep, itself, sure = set(), set(), {}
    for g in found:
        if g.item == uid:
            itself.add(g.system)
        elif g.item == token:
            if g.takes == 0:
                rep.add(g.system)
            elif g.least:
                sure[g.system] = sure.get(g.system, 0) + g.least * g.takes
    return Reach(uid, unlock_tokens(game, unit), tuple(sorted(rep)), tuple(sorted(itself)), sure)


def summary(found: Iterable[Grant]) -> str:
    """A grant list as text (tools, test messages)."""
    return json.dumps([g.__dict__ | {"rows": [r.__dict__ for r in g.rows]} for g in found], default=str)
