"""The Summoner Showdown store (SHOWDOWN STORE): character packs of the running season, sold for gems.

The Showdown lobby's store button opens the store on the tab each round names in store_tabs
(constants.storeTabs.limitedTimeArenaTab); the game shows the button only while the store has that tab. The tab is
titled LTA_STORE_TITLE.

Sources: the store on Season 1's launch day (a 2021-07 video): the season's character packs, CRUELLA DE VIL /
WALL-E / EVE / MOANA SHOWDOWN PACK on top, each "LIMITED TIME OFFER" with the season's remaining time, 10 of the
character's tokens, "5 / 5 AVAILABLE", 900 gems; and a real-money gem pack (not sold here). The game's texts name a
pack for 135 characters ("<NAME> SHOWDOWN PACK", "PURCHASE THIS PACK TO RECEIVE <NAME> TOKENS!"), about all of each
season's roster: content/summoner_showdown/store_packs.json (tools/showdown_store_packs.py) matches each to its unit
and store card art.

Reconstructed:
- Every character of the season's roster that has a pack is on sale from the season's preview to its end, each at
  10 tokens / 900 gems / 5 a season. The video shows only the top four: the order is ours, the current round's
  highest bonus characters first (Cruella and WALL-E, the first two in the video, are round 1's 300-point ones),
  then the roster's.
- The STAMINA PACK and the SHOWDOWN STAMINA BUNDLE are in the game's texts, but nothing shows their contents or
  price: not sold.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING

from arcane_server import clock
from arcane_server.config import PROJECT_ROOT
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import RpcError, Session

if TYPE_CHECKING:
    from arcane_server.game import Game

CONTENT = PROJECT_ROOT / "content" / "summoner_showdown" / "store_packs.json"
TOKENS, PRICE_GEMS, PER_SEASON = 10, 900, 5  # video 02:42: "10", "900", "5 / 5 AVAILABLE"
TAB_NAME, TAB_ICON = "LTA_STORE_TITLE", "icons_store/store_tab_lta_default"
TAB_SORT_ORDER = 120  # after the exchanges (110): the tab is opened from the Showdown lobby
STICKER = "SPECIAL_OFFER_LIMITED_TIME"  # "LIMITED TIME OFFER" (video 02:42)
STATE_KEY = "showdown_store"


@dataclass(frozen=True)
class Pack:
    key: str
    subtitle: str
    unit: int
    art: str
    id: int


@cache
def packs() -> tuple[Pack, ...]:
    return tuple(Pack(**p) for p in json.loads(CONTENT.read_text(encoding="utf-8"))["packs"])


@cache
def _by_unit() -> dict[int, Pack]:
    return {p.unit: p for p in packs()}


@cache
def _by_id() -> dict[int, Pack]:
    return {p.id: p for p in packs()}


def is_item(store_item_id: int) -> bool:
    return store_item_id in _by_id()


def tab_id(game: Game) -> int:
    return int(game.gamedata.single("constants").get("storeTabs", {}).get("limitedTimeArenaTab", 0))


def _now() -> int:
    return clock.now()


def sale(game: Game, now: int) -> tuple[int, int, int] | None:
    """(season index, sale start, sale end) of the season whose store is open at `now`: from its preview to its end."""
    from arcane_server.handlers import summoner_showdown as ss

    toggles = game.settings.toggles
    for r in ss.rounds_at(toggles, now):
        start, end = ss.season_bounds(toggles, r.season_index)
        if start - ss.PREVIEW_S <= now < end:
            return r.season_index, start - ss.PREVIEW_S, end
    return None


def _season_packs(game: Game, season_index: int, now: int) -> list[Pack]:
    """The season's packs, the current (or next) round's highest bonus characters first, then the roster's order."""
    from arcane_server.handlers import summoner_showdown as ss

    toggles = game.settings.toggles
    first = season_index * ss.ROUNDS_PER_SEASON
    rnd = next((r for k in range(first, first + ss.ROUNDS_PER_SEASON) if now < (r := ss.round_at(toggles, k)).end),
               ss.round_at(toggles, first + ss.ROUNDS_PER_SEASON - 1))
    bonus = {u: b.points for b in rnd.rules().bonus for u in b.units}
    roster = rnd.season().units
    order = sorted(range(len(roster)), key=lambda i: (-bonus.get(roster[i], 0), i))
    return [_by_unit()[roster[i]] for i in order if roster[i] in _by_unit()]


def _token(game: Game, p: Pack) -> int:
    return int(game.gamedata.by_id("unit")[p.unit]["promotionMaterial"])


def _bought(state: dict, sale_start: int) -> dict[str, int]:
    s = state.get(STATE_KEY, {})
    return dict(s.get("bought", {})) if s.get("sale") == sale_start else {}


def store_item(game: Game, p: Pack, end: int, bought: int) -> pb.StoreItem:
    it = pb.StoreItem(id=p.id, name_key=p.key, subtitle_key=p.subtitle, main_image=p.art, box_back_asset=p.art,
                      sticker_key=STICKER, expiry=end, special_offer_end_timestamp=end)
    it.cost.CopyFrom(pb.ItemCount(item_id=_gems(), count=PRICE_GEMS))
    it.item_counts.add(item_id=_token(game, p), count_min=TOKENS, count_max=TOKENS, guaranteed=True)
    it.highlighted_items.append(_token(game, p))
    from arcane_server.handlers.inbox_store import NO_LIMIT_TS

    it.purchase_limits.limit_elapsed_timestamp = NO_LIMIT_TS
    it.purchase_limits.purchase_data.add(granularity=pb.LIFETIME_PURCHASE_LIMIT_GRANULARITY,
                                         count=min(bought, PER_SEASON), remaining_purchases=PER_SEASON)
    return it


def _gems() -> int:
    from arcane_server.handlers.inbox_store import GEMS

    return GEMS


def _offered(session: Session) -> bool:
    from arcane_server.handlers.summoner_showdown import UNLOCK_LEVEL

    return session.player.level >= UNLOCK_LEVEL


def items(session: Session, now: int, state: dict | None = None) -> list[pb.StoreItem]:
    w = sale(session.game, now)
    if w is None or not _offered(session):
        return []
    from arcane_server.handlers.inbox_store import _load_state

    bought = _bought(_load_state(session.game, session.public_id) if state is None else state, w[1])
    return [store_item(session.game, p, w[2], bought.get(p.key, 0)) for p in _season_packs(session.game, w[0], now)]


def current_item(session: Session, store_item_id: int) -> pb.StoreItem | None:
    return next((it for it in items(session, _now()) if it.id == store_item_id), None)


def add_store_tab(session: Session, store: pb.StoreResponse, state: dict | None = None) -> None:
    its = items(session, _now(), state)
    if its:
        tab = store.tabs.add(id=tab_id(session.game), sort_order=TAB_SORT_ORDER, name_key=TAB_NAME, icon=TAB_ICON,
                             item_size=pb.MEDIUM_STORE_ITEM_SIZE)
        tab.items.extend(its)
        from arcane_server.handlers.inbox_store import borrow_showcase

        borrow_showcase(store, tab)


async def buy(session: Session, req: pb.BuyStoreItemRequest) -> pb.BuyStoreItemResponse:
    """buy_store_item for a Showdown pack (inbox_store delegates here): pay the gems, grant the tokens."""
    from arcane_server.handlers import inbox_store as st

    now = _now()
    w = sale(session.game, now)
    it = current_item(session, req.store_item_id)
    if w is None or it is None:
        raise RpcError(pb.BAD_REQUEST, f"Summoner Showdown pack {req.store_item_id} is not on sale")
    p = _by_id()[req.store_item_id]
    state = st._load_state(session.game, session.public_id)
    bought = _bought(state, w[1])
    if bought.get(p.key, 0) >= PER_SEASON:
        raise RpcError(pb.BAD_REQUEST, f"{p.key}: {PER_SEASON} already bought this season")
    res = pb.BuyStoreItemResponse()
    st._pay(session.player, res.inventory_delta, [(_gems(), PRICE_GEMS)])
    st._grant(session, res.inventory_delta, st._roll_pack(session.game, it, random.Random()))
    bought[p.key] = bought.get(p.key, 0) + 1
    state[STATE_KEY] = {"sale": w[1], "bought": bought}
    st._save_state(session.game, session.public_id, state)
    st.record_activity(session, "open_pack")
    session.save()
    res.purchase_limits.CopyFrom(store_item(session.game, p, w[2], bought[p.key]).purchase_limits)
    res.next_free_store_item_timestamp = session.player.next_free_store_item_timestamp
    res.refreshed_store.CopyFrom(st.player_store(session, now))
    return res


def content_problems(game: Game) -> list[str]:
    """Every pack's unit, tokens, texts and art exist, its card lists what it highlights, ids do not clash with the store's, every season's roster has
    packs, and the tab id is the client's."""
    from arcane_server.handlers import summoner_showdown as ss
    from arcane_server.handlers.inbox_store import _store_index, unlisted_highlights
    from arcane_server.handlers.leaderboards import _loc_keys

    problems = []
    units, keys, bundles = game.gamedata.by_id("unit"), _loc_keys(game), set(game.content.bundle_sizes)
    if not tab_id(game):
        problems.append("gamedata has no constants.storeTabs.limitedTimeArenaTab")
    taken = set(_store_index())
    for p in packs():
        where = f"Showdown pack {p.key}"
        if p.unit not in units or not units[p.unit].get("promotionMaterial"):
            problems.append(f"{where}: unit {p.unit} has no tokens")
        else:
            problems += [f"{where}: {m}" for m in unlisted_highlights(store_item(game, p, 0, 0))]
        problems += [f"{where}: unknown localization key {k}" for k in (p.key, p.subtitle) if k and k not in keys]
        if p.art.split("/")[0] not in bundles:
            problems.append(f"{where}: missing bundle {p.art.split('/')[0]}")
        if p.id in taken:
            problems.append(f"{where}: id {p.id} clashes with a store item")
    if len(_by_id()) != len(packs()) or len(_by_unit()) != len(packs()):
        problems.append("store_packs.json: an id or a unit appears twice")
    problems += [f"Summoner Showdown season {s.code}: no pack for any roster character" for s in ss.seasons()
                 if not any(u in _by_unit() for u in s.units)]
    return problems
