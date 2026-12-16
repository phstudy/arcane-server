"""The parts the client shows or needs for every instance of a mode: ONE list (PARTS), checked at startup.

A mode type (event tower, scheduled event, raid, leaderboard contest, login calendar, exchange) has parts the client
reads for each of its instances: a tower event's exchange (TowerEvent.shipment_def_id -> the store's exchange tab), its
milestone table (milestone_reward_table_id -> the milestone popup), its floors' enemies and rewards (the tower map),
its tier chests, its announcement mail (the inbox); a scheduled event's tiers' rewards and enemies, its exchange, its
group's store tab and mail; a raid's tier chests, battles, exchange and milestone table; a contest's start mail; ...
Each Part lists, for every served instance, the gaps: an instance that lacks the part. A gap with no data to fill it is
documented in DOCUMENTED_GAPS with the reason; the startup check (`problems`) fails on any undocumented gap and on a
documented one that is filled now, so a new instance cannot ship without its parts (the Rapunzel tower once shipped
without its exchange).

Where the parts come from (what the client reads): proto TowerEvent / Event / EventGroup fields, the tower map
(TowerMap nodes, progression_rewards), the event tier panel (possible rewards, enemy preview, the battle), the raid
screen (tiers, chests, RAID EXCHANGE button, milestones), the contest and calendar mails (inbox), gamedata
shipmentNameMap (the exchanges the client names).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arcane_server.game import Game


@dataclass(frozen=True)
class Part:
    mode: str  # mode type
    name: str  # the part
    client_reads: str  # where the client shows / needs it
    gaps: Callable[["Game"], Iterable[tuple[str, str]]]  # (instance, detail) of every instance without the part


def _cat(game: "Game"):
    from arcane_server.handlers import events

    return events.catalog(game)


def _served_exchanges(game: "Game") -> set[int]:
    from arcane_server.handlers import inbox_store

    return set(inbox_store._shipment_templates(game.gamedata)) | set(_cat(game).exchanges)


def _group_name(cat, gid: int) -> str:
    g = cat.groups.get(gid)
    return g.name if g is not None else str(gid)


# --- event towers -----------------------------------------------------------------------------------------------


def _tower_exchange(game):
    served, cat = _served_exchanges(game), _cat(game)
    for t in cat.tower_events.values():
        if t.shipment_def_id not in served:
            yield f"tower event {t.content_id}", f"exchange {t.shipment_def_id} has no content"
        for m in (td.maps if (td := cat.tower_defs.get(t.content_id)) is not None else ()):
            if m.shipment_def_id_override and m.shipment_def_id_override not in served:
                yield f"tower event {t.content_id}", f"map {m.id.map_id} exchange {m.shipment_def_id_override} has no content"


def _tower_milestones(game):
    cat = _cat(game)
    for t in cat.tower_events.values():
        if t.milestone_reward_table_id not in cat.milestones:
            yield f"tower event {t.content_id}", f"milestone table {t.milestone_reward_table_id} missing"


def _tower_club_milestones(game):
    cat = _cat(game)
    for t in cat.tower_events.values():
        if (table := cat.milestones.get(t.milestone_reward_table_id)) is not None and not table.club_rewards:
            yield f"tower event {t.content_id}", f"milestone table {table.id} has no club milestones"


def _tower_floors(game):
    cat = _cat(game)
    for t in cat.tower_events.values():
        td = cat.tower_defs.get(t.content_id)
        if td is None:
            yield f"tower event {t.content_id}", "no tower definition"
            continue
        for m in td.maps:
            for i, n in enumerate(m.nodes):
                b = n.battle_data
                if not b.possible_enemies or not b.possible_reward_ranges:
                    yield f"tower event {t.content_id}", f"map {m.id.map_id} floor {i}: enemies or rewards missing"


def _tower_chests(game):
    cat = _cat(game)
    for t in cat.tower_events.values():
        td = cat.tower_defs.get(t.content_id)
        for m in td.maps if td is not None else ():
            if not m.progression_rewards:
                yield f"tower event {t.content_id}", f"map {m.id.map_id}: no tier chest"


def _group_mail(kind: str):
    def gaps(game):
        from arcane_server.handlers import event_mail

        cat = _cat(game)
        groups = ({t.event_group_id for t in cat.tower_events.values()} if kind == "tower"
                  else {e.event_group_id for e in cat.events.values()}
                  - {t.event_group_id for t in cat.tower_events.values()})
        for gid in sorted(groups):
            if gid in cat.groups and not event_mail.MAIL.get(gid):
                yield f"group {gid} ({_group_name(cat, gid)})", "no announcement mail"
    return gaps


# --- scheduled events (story, trials, boss, one-time) ---------------------------------------------------------------


def _event_rotation(game):
    cat = _cat(game)
    lanes = {g for lane in cat.lanes for g in lane.groups} | cat.permanent_groups()
    for gid, g in cat.groups.items():
        if gid not in lanes:
            yield f"group {gid} ({g.name})", "in no rotation lane"


def _event_rewards(game):
    for e in _cat(game).events.values():
        for t in e.tiers:
            n = t.battle_node
            if not n.possible_reward_ranges and not n.possible_rewards:
                yield f"event {e.content_id} ({e.name})", f"tier {t.id.tier_index}: no rewards"


def _event_enemies(game):
    from arcane_server.handlers import events

    cat = _cat(game)
    for e in cat.events.values():
        for t in e.tiers:
            plan = events.event_enemy_plan(game.gamedata, cat, e, t)
            if not any(plan.waves):
                yield f"event {e.content_id} ({e.name})", f"tier {t.id.tier_index}: no enemies"


def _event_exchange(game):
    served = _served_exchanges(game)
    for e in _cat(game).events.values():
        if e.shipment_def_id and e.shipment_def_id not in served:
            yield f"event {e.content_id} ({e.name})", f"exchange {e.shipment_def_id} has no content"


def _group_store_tab(game):
    from arcane_server.handlers import festivals, inbox_store, login_calendars

    cat = _cat(game)
    tabs = {t.id for t in inbox_store.original_store().tabs} | {f.tab for f in festivals.FESTIVALS}
    tabs.add(login_calendars.TAB_ID)
    for gid, g in cat.groups.items():
        if g.store_deep_link_tab_id and g.store_deep_link_tab_id not in tabs:
            yield f"group {gid} ({g.name})", f"store tab {g.store_deep_link_tab_id} not served"


def _event_currency_sink(game):
    """Every CURRENCY awarded by a rotating event is spendable (store item, shipment/exchange, or event entry cost).
    Gold and Gems (inbox_store.GOLD / GEMS) are universal currencies spent across upgrades, refreshes and the store."""
    from arcane_server.handlers import inbox_store

    cat = _cat(game)
    inv = game.gamedata.by_id("inventoryItem")
    store_costs = {it.cost.item_id for it in inbox_store._all_items(inbox_store.base_store()) if it.cost.item_id}
    ship_costs = {it.cost.item_id for sh in inbox_store._shipment_templates(game.gamedata).values()
                  for it in sh.items if it.cost.item_id}
    universal_currencies = {inbox_store.GOLD, inbox_store.GEMS}
    spendable = store_costs | ship_costs | universal_currencies

    rotating = {g for lane in cat.lanes for g in lane.groups} & cat.servable_groups()
    entry_costs: set[int] = set()
    awarded: dict[int, set[int]] = {}
    for e in cat.events.values():
        if e.event_group_id not in rotating:
            continue
        for t in e.tiers:
            bn = t.battle_node
            if bn.entry_cost_id:
                entry_costs.add(bn.entry_cost_id)
            for r in list(bn.possible_rewards) + list(bn.possible_reward_ranges):
                meta = inv.get(r.item_id)
                if meta and meta.get("type") == "CURRENCY":
                    awarded.setdefault(r.item_id, set()).add(e.event_group_id)

    for cid, gids in sorted(awarded.items()):
        if cid not in spendable and cid not in entry_costs:
            name = inv[cid].get("nameKey", str(cid))
            for gid in sorted(gids):
                yield f"group {gid} ({_group_name(cat, gid)})", f"event currency {cid} ({name}) has no store chest or exchange"


# --- raids ---------------------------------------------------------------------------------------------------------


def _raid_chests(game):
    from arcane_server.handlers import raids

    for info in raids.RAIDS.values():
        tiers = raids.raid_content(info.content).get("tiers") or []
        if len(tiers) != info.tiers:
            yield f"raid {info.id}", f"{len(tiers)} tier chests for {info.tiers} tiers"
        for i, t in enumerate(tiers):
            if not t.get("rewards"):
                yield f"raid {info.id}", f"tier {i}: empty chest"


def _raid_exchange(game):
    from arcane_server.handlers import raids

    served = _served_exchanges(game)
    for info in raids.RAIDS.values():
        if raids.exchange_def_id(game.gamedata, info) not in served:
            yield f"raid {info.id}", "exchange has no content"


def _raid_milestones(game):
    from arcane_server.handlers import raid_milestones, raids

    for info in raids.RAIDS.values():
        if not raid_milestones.milestones(info):
            yield f"raid {info.id}", "no milestone rewards"


# --- leaderboard contests ------------------------------------------------------------------------------------------


def _contest_start_mail(game):
    from arcane_server.handlers import leaderboards

    rotating = set(leaderboards.ROTATION) | {k for k, *_ in leaderboards.DATED}
    for k in leaderboards.KINDS:
        if k.key in rotating and not k.start_mail:
            yield f"contest {k.key}", "no start mail"


# --- passport, Summoner Showdown, Summoner Challenges ---------------------------------------------------------------


def _passport_rewards(game):
    from arcane_server.handlers import passport

    for season in passport.catalog(game).seasons:
        if not season.rewards or not any(any(tracks) for tracks in season.rewards):
            yield f"passport season {season.id} ({season.name_key})", "no level rewards"


def _passport_quests(game):
    from arcane_server.handlers import passport

    for season in passport.catalog(game).seasons:
        if not season.weeks or not all(season.weeks):
            yield f"passport season {season.id} ({season.name_key})", "a week without quests"


def _showdown_rounds(game):
    from arcane_server.handlers import summoner_showdown

    for season in summoner_showdown.seasons():
        if len(season.rounds) != summoner_showdown.ROUNDS_PER_SEASON:
            yield f"showdown season {season.code}", f"{len(season.rounds)} rounds"
        if not season.units:
            yield f"showdown season {season.code}", "no eligible characters"


def _daily_tiers(game):
    from arcane_server.handlers import events

    cat = _cat(game)
    for cid in events._daily_event_defs():
        e = events._daily_event(cid, 0)
        for t in e.tiers:
            n = t.battle_node
            if not n.possible_reward_ranges and not n.possible_rewards:
                yield f"summoner challenge {cid} ({e.name})", f"tier {t.id.tier_index}: no rewards"
            if not any(events.event_enemy_plan(game.gamedata, cat, e, t).waves):
                yield f"summoner challenge {cid} ({e.name})", f"tier {t.id.tier_index}: no enemies"


# --- login calendars, exchanges ------------------------------------------------------------------------------------


def _calendar_mail(game):
    from arcane_server.handlers import login_calendars

    for c in login_calendars.CALENDARS:
        if c.mail is None and not c.evergreen:  # (an always-on one has no sale start to announce)
            yield f"login calendar {c.key}", "no announcing mail"


def _named_exchanges(game):
    served = _served_exchanges(game)
    for m in game.gamedata.table("shipmentNameMap"):
        for n in m.get("names") or ():
            if int(n["shipmentDef"]) not in served:
                yield f"exchange {n['shipmentDef']} ({n.get('nameKey', '')})", "named by the client, not served"


PARTS: tuple[Part, ...] = (
    Part("event tower", "exchange", "TowerEvent.shipment_def_id: the tower's exchange tab", _tower_exchange),
    Part("event tower", "milestones", "TowerEvent.milestone_reward_table_id: the milestone popup", _tower_milestones),
    Part("event tower", "club milestones", "the milestone popup's CLUB tab", _tower_club_milestones),
    Part("event tower", "floors", "tower map nodes: enemy preview, rewards, battle", _tower_floors),
    Part("event tower", "tier chests", "TowerMap.progression_rewards: the chest after the last floor", _tower_chests),
    Part("event tower", "mail", "inbox: coming soon / started", _group_mail("tower")),
    Part("scheduled event", "rotation", "the event list (an event group in a lane or permanent)", _event_rotation),
    Part("scheduled event", "tier rewards", "tier panel POSSIBLE REWARDS", _event_rewards),
    Part("scheduled event", "tier enemies", "tier panel enemies and the battle", _event_enemies),
    Part("scheduled event", "exchange", "Event.shipment_def_id: the event's exchange tab", _event_exchange),
    Part("scheduled event", "store tab", "EventGroup.store_deep_link_tab_id: the STORE button", _group_store_tab),
    Part("scheduled event", "currency sink", "store chest, exchange, or entry cost for each event currency", _event_currency_sink),
    Part("scheduled event", "mail", "inbox: preview / start / last chance", _group_mail("event")),
    Part("raid", "tier chests", "raid screen REWARDS (chests per tier)", _raid_chests),
    Part("raid", "exchange", "raid screen RAID EXCHANGE", _raid_exchange),
    Part("raid", "milestones", "raid milestone popup", _raid_milestones),
    Part("leaderboard contest", "start mail", "inbox: the contest has begun", _contest_start_mail),
    Part("passport season", "level rewards", "passholder reward track", _passport_rewards),
    Part("passport season", "quests", "passholder QUESTS tab, every week", _passport_quests),
    Part("showdown season", "rounds", "Summoner Showdown rounds and eligible characters", _showdown_rounds),
    Part("summoner challenge", "tiers", "daily challenge tiers: rewards and enemies", _daily_tiers),
    Part("login calendar", "mail", "inbox: the calendar is on sale", _calendar_mail),
    Part("exchange", "content", "gamedata shipmentNameMap: the exchange tabs", _named_exchanges),
)

# (mode, part, instance) -> why it stays missing (no data for it). The start fails on a gap not listed here and on an
# entry whose gap is filled now.
_PERMANENT = "a permanent (lifetime) event group: always open, so no run to announce"
DOCUMENTED_GAPS: dict[tuple[str, str, str], str] = {
    ("scheduled event", "mail", "group 2020070800000001 (EVENT_202007_HIROHAMADAMARQUEE_META_NAME)"): _PERMANENT,
    ("scheduled event", "mail", "group 5612093870412290 (EVENT_202008_BIGHERO6_LEGENDARY_META_NAME)"): _PERMANENT,
    ("scheduled event", "mail", "group 7275427826879577 (Event_Onboarding_Elastigirl_A_META_NAME)"): _PERMANENT,
    ("scheduled event", "mail", "group 8342063561487115 (SCHEDULEDEVENTGROUP_EVENT_ONBOARDING_ALADDIN_NAME)"):
        _PERMANENT,
    ("leaderboard contest", "start mail", "contest RESCUE_RANGERS"): "the client has no start mail text for it",
    ("leaderboard contest", "start mail", "contest RAYA"): "the client has no start mail text for it (2021)",
    ("login calendar", "mail", "login calendar free_gear_t7_t8"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar friendly_brawls"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar stitch_day"):
        "its only mail (INBOX_EVENT_202106_STITCHDAY_*) points to a Stitch Day Bundle the store does not sell",
    ("login calendar", "mail", "login calendar anniversary_y1_hades"):
        "the client has no mail text for it (its 2021 anniversary mail is about a talisman)",
    ("login calendar", "mail", "login calendar calhoun_wedding"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar free_gems_25"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar free_energy_25"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar free_runes_25"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar free_ultimate_25"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar bermuda_merlin"): "the client has no mail text for it",
    ("login calendar", "mail", "login calendar winter_vacation_genie"):
        "the client has no mail text for it (its 2021 winter mails are about Mistletokens)",
    ("exchange", "content", "exchange 8553112811987766 (SHIPMENT_TITLE_GRAND_CAMPAIGN)"):
        "a name only: no item or screen links to it and its offers are in no source",
    ("exchange", "content", "exchange 6575431073559429 (SHIPMENT_TITLE_LTA)"):
        "a name only: no item or screen links to it and its offers are in no source",
}


@dataclass(frozen=True)
class Gap:
    mode: str
    part: str
    instance: str
    detail: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.mode, self.part, self.instance)


def gaps(game: "Game") -> list[Gap]:
    """Every instance of every mode without one of its parts (documented or not)."""
    return [Gap(p.mode, p.name, inst, detail) for p in PARTS for inst, detail in p.gaps(game)]


def problems(game: "Game") -> list[str]:
    """Startup check: undocumented gaps (fill the part, or document it in DOCUMENTED_GAPS with the reason) and
    documented gaps that are filled now (remove the entry)."""
    found = gaps(game)
    keys = {g.key for g in found}
    out = [f"{g.mode} {g.part}: {g.instance}: {g.detail} (add the part, or document it in "
           f"required_parts.DOCUMENTED_GAPS with why no data exists)" for g in found if g.key not in DOCUMENTED_GAPS]
    out += [f"required_parts.DOCUMENTED_GAPS lists {k}, which is no longer missing: remove it"
            for k in DOCUMENTED_GAPS if k not in keys]
    return out
