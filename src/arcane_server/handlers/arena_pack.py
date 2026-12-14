"""The daily Arena Pack ("ARENA REWARD") and its Friendly Brawls twin ("FRIENDLY BRAWLS REWARD").

How the client shows it (on PvP mode select, the PvP lobby, PvP battle results, the Summoner Showdown footer and
results, and the Friendly Brawls mode view for the social one):
- it reads the player activity constants.playerActivities.dailyPvp (socialDailyPvp) and the player's count of the
  currency constants.currencyIds.dailyPvpReward (dailySocialPvpReward);
- currency > 0: OPEN NOW; a tap buys the first item of the store tab constants.storeTabs.dailyPvpRewardTab
  (socialDailyPvpRewardTab);
- activity present: its stars as current / required; a tap alerts DAILY_PVP_REWARD_NEED_MORE_STARS_ALERT until it is
  complete, then sends claim_activity and, on success, buys the pack as above;
- no activity and no currency: locked, "NEXT IN:" Player.day_end_timestamp; a tap alerts
  DAILY_PVP_REWARD_NOT_READY_ALERT ("ARENA PACK IS AVAILABLE ONCE EVERY 24 HOURS").

The server's side, as the original (measured on the device in 2020: daily PvP activity 8030963971435510, 6 / 10
stars, reward 1 x 6427102085593952, deep link 11; the store item texts STORE_ITEM_DAILY_PVP_REWARD_DESC and
STORE_ITEM_SOCIAL_PVP_REWARD_DESC name the 10 stars of each kind):
- one activity of each kind per player-local game day, handed out with the daily quests (inbox_store) and reset with
  them; claimed through claim_activity like any quest (it then leaves the player: the widget falls back to the
  currency, then to NEXT IN);
- stars: the engine's star rating of the player's team for each battle (the battle server reports it as
  MultiplayerBattleTeamResult.star_count: 3 for a win, 0..2 for a loss); a battle the patched client simulates
  itself reports only win / loss: 3 / 0 (ours). PvP Arena battles and Summoner Showdown battles (LTA_INFO_BODY: as
  normal PvP Arena battles) count for the Arena Pack, Friendly Brawls for the social one; Sorcerer's Tournament
  battles for neither;
- the pack: a hidden store tab per kind (the store does not list a tab with `hidden`), its one item priced 1 of the
  currency. Its contents (content/pvp/arena_pack.json, an estimate: the original's odds are not known): 10,000 gold
  and one token of each character / spell the running PvP season's mail names for the pack (pvp.SEASON_MAIL), else
  of the season's featured character (its weekly reward token).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

from arcane_server import clock, content_data
from arcane_server.inventory import item_count
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import RpcError, Session

if TYPE_CHECKING:
    from arcane_server.game import Game
    from arcane_server.gamedata import Gamedata
    from arcane_server.handlers.pvp import PendingBattle

CONTENT = "pvp/arena_pack.json"
GOLD = 13
WIN_STARS, LOSS_STARS = 3, 0  # a battle without the engine's rating (simulated by the patched client): ours
PACK_ART = "store_pouch_1x_pvp/pouch_1x_pvp"
TAB_NAME = "STORE_TAB_NAME_DAILY_PVP_REWARD"
# after every store column (the highest, the Showdown tab, is 120): the client sorts the tabs by sort order
# (StoreData..ctor) and the store opens on the first, hidden or not, so a hidden tab sorted first would be the page a
# player sees when opening the store from home
TAB_SORT_ORDER = 1000


@dataclass(frozen=True)
class Kind:
    key: str  # "pvp" | "social"
    activity_type: int
    activity_const: str  # constants.playerActivities
    currency_const: str  # constants.currencyIds
    tab_const: str  # constants.storeTabs
    name_key: str
    desc_key: str
    deep_link: int
    item_id: int  # the pack's store item (ours: the original's id was never seen)
    item_name: str
    item_desc: str
    tab_icon: str


ARENA = Kind("pvp", pb.DAILY_PVP_ACTIVITY, "dailyPvp", "dailyPvpReward", "dailyPvpRewardTab",
             "DAILY_PVP_STARS_NAME_KEY", "DAILY_PVP_STARS_DESC_KEY", 11, 9100000000000101,
             "STORE_ITEM_DAILY_PVP_REWARD_NAME", "STORE_ITEM_DAILY_PVP_REWARD_DESC", "icons_store/store_tab_pvp")
# the social activity's name keys were never seen (the widget shows none): ours, in the arena one's form
SOCIAL = Kind("social", pb.DAILY_SOCIAL_PVP_ACTIVITY, "socialDailyPvp", "dailySocialPvpReward",
              "socialDailyPvpRewardTab", "DAILY_SOCIAL_PVP_STARS_NAME_KEY", "DAILY_SOCIAL_PVP_STARS_DESC_KEY", 32,
              9100000000000102, "STORE_ITEM_SOCIAL_PVP_REWARD_NAME", "STORE_ITEM_SOCIAL_PVP_REWARD_DESC",
              "icons_store/store_tab_social_pvp")
KINDS = (ARENA, SOCIAL)
BY_KEY = {k.key: k for k in KINDS}
BY_ITEM = {k.item_id: k for k in KINDS}


def _now() -> int:
    return clock.now()


def _constant(gd: Gamedata, group: str, name: str) -> int:
    return int((gd.single("constants").get(group) or {}).get(name) or 0)


def activity_id(gd: Gamedata, kind: Kind) -> int:
    return _constant(gd, "playerActivities", kind.activity_const)


def currency(gd: Gamedata, kind: Kind) -> int:
    return _constant(gd, "currencyIds", kind.currency_const)


def tab_id(gd: Gamedata, kind: Kind) -> int:
    return _constant(gd, "storeTabs", kind.tab_const)


@cache
def _doc() -> dict:
    return content_data.doc(CONTENT)


def required_stars() -> int:
    return int(_doc()["required_stars"])


# --- the daily activity --------------------------------------------------------------------------------------------


def activities(gd: Gamedata, ref: int) -> list[pb.PlayerActivity]:
    """Today's activities of both kinds (`ref`: the day's start, the daily quests' telemetry ref)."""
    out = []
    for k in KINDS:
        a = pb.PlayerActivity(definition_id=activity_id(gd, k), name=k.name_key, description=k.desc_key,
                              type=k.activity_type, required_value=required_stars(),
                              deep_link_location=k.deep_link, telemetry_ref_id=ref)
        a.rewards.add(id=currency(gd, k), count=1)
        out.append(a)
    return out


def is_activity(a: pb.PlayerActivity) -> bool:
    return a.type in {k.activity_type for k in KINDS}


def battle_stars(b: PendingBattle, won: bool) -> int:
    """The player's stars for a finished battle: the engine's rating of their team when a battle server reported
    it, else WIN_STARS / LOSS_STARS."""
    if b.stars and 0 <= b.team < len(b.stars):
        return int(b.stars[b.team])
    return WIN_STARS if won else LOSS_STARS


def record(session: Session, kind_key: str, stars: int) -> None:
    """Add a battle's stars to today's activity of `kind_key` (none once claimed today) and push it to the client.
    Does not save: the result handler saves the player."""
    from arcane_server.handlers.inbox_store import _push_activity, refresh_daily_activities

    refresh_daily_activities(session)
    k = BY_KEY[kind_key]
    aid = activity_id(session.game.gamedata, k)
    a = next((a for a in session.player.activities if a.definition_id == aid and a.type == k.activity_type), None)
    if a is None or stars <= 0 or a.current_value >= a.required_value:
        return
    a.current_value = min(a.required_value, a.current_value + stars)
    _push_activity(session, a)


def record_battle(session: Session, kind_key: str, b: PendingBattle, won: bool) -> None:
    record(session, kind_key, battle_stars(b, won))


def scenario_progress(session, kind_key: str, stars: int) -> str:
    """Quick-entry scenario (scenarios.py "arena-pack"): today's activity of `kind_key` at `stars` (handed out again
    when it was claimed today), none of its currency."""
    from arcane_server.handlers.inbox_store import _day_start, refresh_daily_activities
    from arcane_server.inventory import consume_item

    refresh_daily_activities(session)
    k, gd, p = BY_KEY[kind_key], session.game.gamedata, session.player
    aid = activity_id(gd, k)
    a = next((a for a in p.activities if a.definition_id == aid), None)
    if a is None:
        a = next(x for x in activities(gd, _day_start(_now())) if x.definition_id == aid)
        p.activities.append(a)
        a = p.activities[-1]
    a.current_value = min(stars, a.required_value)
    if (have := item_count(p, currency(gd, k))) > 0:
        consume_item(p, currency(gd, k), have)
    session.save()
    return f"{k.key} pack: {a.current_value}/{a.required_value} stars today, no {k.currency_const}"


# --- the pack ------------------------------------------------------------------------------------------------------


def season_tokens(gd: Gamedata, now: int) -> list[int]:
    """The token items the running PvP season puts in the pack: those its season mail names, else its featured
    character's (the weekly reward token)."""
    from arcane_server.handlers import pvp

    row = pvp.season_row(gd, pvp.season_index(now))
    prefix = pvp.SEASON_MAIL_OF_ROW.get(int(row.get("id", 0)))
    if prefix is not None and prefix in _doc()["season_tokens"]:  # (a missing entry: content_problems names it)
        return [int(i) for i in _doc()["season_tokens"][prefix]]
    for rr in row.get("rankRewards") or []:
        for x in rr.get("weeklyRewards") or []:
            if int(x["itemId"]) != GOLD:
                return [int(x["itemId"])]
    return []


def _takeover_items(now: int) -> list[int]:
    from arcane_server import live_content

    tk = live_content.takeover(now)
    return list(tk.pack_items) if tk else []


def contents(gd: Gamedata, now: int) -> list[tuple[int, int]]:
    """What one pack holds at `now` (fixed: every item guaranteed): the base items, the season's tokens and those an
    arena takeover running then adds (live_content pack_items), token_count of each token."""
    n = int(_doc()["token_count"])
    tokens = list(dict.fromkeys(season_tokens(gd, now) + _takeover_items(now)))
    return [(int(x["item_id"]), int(x["count"])) for x in _doc()["items"]] + [(t, n) for t in tokens]


def art(now: int) -> str:
    """The pack art: an arena takeover's (the art its results widget shows), else the PvP pouch."""
    from arcane_server import live_content

    tk = live_content.takeover(now)
    return tk.home.pvp_pack_asset if tk and tk.home.pvp_pack_asset else PACK_ART


def store_item(gd: Gamedata, kind: Kind, now: int) -> pb.StoreItem:
    from arcane_server.handlers.inbox_store import NO_LIMIT_TS

    asset = art(now)
    it = pb.StoreItem(id=kind.item_id, name_key=kind.item_name, subtitle_key=kind.item_desc, main_image=asset,
                      box_back_asset=asset)
    it.cost.CopyFrom(pb.ItemCount(item_id=currency(gd, kind), count=1))
    for item, n in contents(gd, now):
        it.item_counts.add(item_id=item, count_min=n, count_max=n, guaranteed=True)
    it.highlighted_items.extend(t for t, _ in contents(gd, now)[len(_doc()["items"]):])
    it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
    return it


def is_item(store_item_id: int) -> bool:
    return store_item_id in BY_ITEM


def current_item(session: Session, store_item_id: int) -> pb.StoreItem | None:
    k = BY_ITEM.get(store_item_id)
    return None if k is None else store_item(session.game.gamedata, k, _now())


def add_store_tabs(session: Session, store: pb.StoreResponse) -> None:
    """Both packs' tabs, hidden: the client reaches them only through the widget (BuyFirstItemOnTab)."""
    from arcane_server.handlers.inbox_store import borrow_showcase

    gd, now = session.game.gamedata, _now()
    for k in KINDS:
        tab = store.tabs.add(id=tab_id(gd, k), sort_order=TAB_SORT_ORDER, name_key=TAB_NAME, icon=k.tab_icon,
                             hidden=True, item_size=pb.THIN_STORE_ITEM_SIZE)  # the pouch art is tall: the thin card
        tab.items.append(store_item(gd, k, now))
        borrow_showcase(store, tab)


async def buy(session: Session, req: pb.BuyStoreItemRequest) -> pb.BuyStoreItemResponse:
    """buy_store_item for a pack (inbox_store delegates here): take 1 of its currency, grant the contents."""
    from arcane_server.handlers import inbox_store as st

    k = BY_ITEM[req.store_item_id]
    gd, now = session.game.gamedata, _now()
    if item_count(session.player, currency(gd, k)) < 1:
        raise RpcError(pb.BAD_REQUEST, f"{k.item_name}: no {k.currency_const} to open it with")
    it = store_item(gd, k, now)
    res = pb.BuyStoreItemResponse()
    st._pay(session.player, res.inventory_delta, [(currency(gd, k), 1)])
    st._grant(session, res.inventory_delta, st._roll_pack(session.game, it, random.Random()), cards=True)
    st.record_activity(session, "open_pack")
    session.save()
    res.purchase_limits.CopyFrom(it.purchase_limits)
    res.next_free_store_item_timestamp = session.player.next_free_store_item_timestamp
    res.refreshed_store.CopyFrom(st.player_store(session, now))
    return res


# --- startup check -------------------------------------------------------------------------------------------------


def content_problems(game: Game) -> list[str]:
    """The client's constants name each kind's activity, currency and tab; the currencies are CURRENCY items; the
    pack table names real items, a token list for every PvP season mail and nothing else; the cards list what they
    highlight; the texts and art exist; the ids do not clash with the store's."""
    from arcane_server.handlers import pvp
    from arcane_server.handlers.inbox_store import _store_index, unlisted_highlights
    from arcane_server.handlers.leaderboards import _loc_keys

    gd = game.gamedata
    items = {int(i["id"]): i for i in gd.table("inventoryItem")}
    keys, bundles = _loc_keys(game), set(game.content.bundle_sizes)
    fix = f"(fix content/{CONTENT} or handlers/arena_pack.py KINDS)"
    out = []
    for k in KINDS:
        for group, name, value in (("playerActivities", k.activity_const, activity_id(gd, k)),
                                   ("currencyIds", k.currency_const, currency(gd, k)),
                                   ("storeTabs", k.tab_const, tab_id(gd, k))):
            if not value:
                out.append(f"{k.key}: gamedata has no constants.{group}.{name} {fix}")
        if currency(gd, k) and (items.get(currency(gd, k)) or {}).get("type") != "CURRENCY":
            out.append(f"{k.key}: constants.currencyIds.{k.currency_const} {currency(gd, k)} is not a CURRENCY item")
        out += [f"{k.key}: unknown localization key {key} {fix}" for key in (k.item_name, k.item_desc) if key not in keys]
        if k.item_id in _store_index():
            out.append(f"{k.key}: pack id {k.item_id} clashes with a store item: pick a free id in KINDS")
    if len({tab_id(gd, k) for k in KINDS}) != len(KINDS):
        out.append(f"the kinds share a store tab {fix}")
    if TAB_NAME not in keys:
        out.append(f"unknown localization key {TAB_NAME} (handlers/arena_pack.py TAB_NAME)")
    if PACK_ART.split("/")[0] not in bundles:
        out.append(f"missing bundle {PACK_ART.split('/')[0]} (handlers/arena_pack.py PACK_ART)")
    if required_stars() <= 0 or int(_doc()["token_count"]) <= 0:
        out.append(f"required_stars and token_count must be positive {fix}")
    for x in _doc()["items"]:
        if int(x["item_id"]) not in items or int(x["count"]) <= 0:
            out.append(f"pack item {x} is not an item with a positive count {fix}")
    tokens = _doc()["season_tokens"]
    out += [f"PvP season mail {p} has no season_tokens entry: add the tokens its text says the pack gives {fix}"
            for p in pvp.SEASON_MAIL if p not in tokens]
    out += [f"season_tokens {p} is not a PvP season mail (pvp.SEASON_MAIL) {fix}" for p in tokens if p not in pvp.SEASON_MAIL]
    for p, ids in tokens.items():
        out += [f"season_tokens {p}: {i} is not a token item {fix}" for i in ids
                if (items.get(int(i)) or {}).get("type") not in ("UNIT_PROMOTION_MATERIAL", "SPELL_MATERIAL")]
    for i in range(len(gd.table("pvpSeason"))):
        start = pvp.season_bounds(i)[0]
        if not season_tokens(gd, start):
            out.append(f"PvP season {i} (pvpSeason row {pvp.season_row(gd, i).get('id')}) puts no token in the pack")
        out += unlisted_highlights(store_item(gd, ARENA, start))
    return out
