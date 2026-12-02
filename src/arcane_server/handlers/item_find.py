"""item_find: where can the player get an item? The client calls it when the player taps FIND
on an item (gear, ability materials, character tokens, currencies ...) and lists one row per source, each with a
GO / BATTLE button that navigates there.

The rows are the grants of item_sources.py (the one list of every way the server grants an item) that run now, so
FIND lists exactly what this server grants (no reference answers are known). Each grant names its row; this module
fills the rows with the player's own view of them:

- campaigns: the battle's CampaignRewardsPreview (its loot split into first-time and possible rewards); the client
  shows the battle with its entry cost, stars and attempts and starts it (or opens the map).
- campaigns_with_map_rewards: the campaigns whose map chest offers the item.
- daily_events / scheduled_events: EventIdentifier of each event tier (the client looks the event up in the
  get_daily_events / get_scheduled_events responses); daily events of the coming days too ("available in" timer).
- tower_events / towers: ItemFindTower of each tower event map / Towers of Endurance map (TowerSelect).
- shipments: the exchanges selling it (shipment_def_ids / shipment_locations); those with an unpurchased slot right
  now are also active, and their direct-item slots are listed in active_shipments (bought in place).
- store_items: the player's own copy of each store item (limits, prices), special offers, Mystic Leap, Sorcery Surge
  and festival packs included (the client lists each as a store row and buys it in place); `store` set with them.
- raids: one row per raid tier.
- club_dungeon, expeditions, club_war, arena, koth, passport_season_level_rewards: flags; pvp_pack with its asset.
- player_activity_locations: the activity types (daily quests, achievements, passholder quests, contest quests).

Sources the client's FIND has no row for are not shown: leaderboard contests' rank and milestone rewards, login /
streak calendars, stamp cards, Summoner Showdown, mail, friends' gifts, club quests and requests.
"""

from __future__ import annotations

import logging

from arcane_server import energy, item_sources
from arcane_server.handlers import campaign as campaign_mod
from arcane_server.handlers import events, inbox_store, raids
from arcane_server.item_sources import DAY, Grant
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import Session, rpc

log = logging.getLogger(__name__)

# Summoner Challenges are listed for the days get_daily_events shows (today and the next ones), the others while they
# run.
AHEAD = (events.DAILY_EVENTS_SHOWN_DAYS - 1) * DAY + 1
FLAGS = ("club_dungeon", "expeditions", "club_war", "arena", "koth", "passport_season_level_rewards")


def campaign_preview(gd, ident: campaign_mod.Ident) -> pb.CampaignRewardsPreview:
    p = pb.CampaignRewardsPreview(campaign_identifier=campaign_mod.ident_msg(ident))
    for r in campaign_mod.node_loot(gd, ident):
        if r.loot_tag == pb.FIRST_TIME_REWARD:
            p.first_time_reward_ranges.append(r)
            p.first_time_rewards.add(item_id=r.item_id, count=r.count_max, loot_tag=r.loot_tag,
                                     guaranteed=r.guaranteed, vip_exclusive=r.vip_exclusive)
        elif r.loot_tag in item_sources.CAMPAIGN_TAGS:
            p.possible_reward_ranges.append(r)
            p.possible_rewards.add(item_id=r.item_id, count=r.count_max, loot_tag=r.loot_tag,
                                   guaranteed=r.guaranteed, vip_exclusive=r.vip_exclusive)
    return p


def _slot_has(slot: pb.ShipmentItem, item_id: int) -> bool:
    if slot.HasField("store_item"):
        return any(c.item_id == item_id for c in slot.store_item.item_counts)
    return slot.item.item_id == item_id and slot.item.count > 0


def add_shipments(res: pb.ItemFindResponse, ships: list[pb.Shipment], item_id: int) -> None:
    for sh in ships:
        slots = [s for s in sh.items if _slot_has(s, item_id)]
        if not slots:
            continue
        res.shipment_def_ids.append(sh.def_id)
        res.shipment_locations.append(sh.location)
        open_slots = [s for s in slots if not s.purchased and not s.is_locked and not sh.is_locked]
        if not open_slots:
            continue
        res.active_shipment_def_ids.append(sh.def_id)
        res.active_shipment_locations.append(sh.location)
        for s in open_slots:
            if s.HasField("store_item"):
                continue  # packs are bought in the shipment screen (the row navigates there)
            res.active_shipments.add(
                id=s.id, shipment_id=sh.def_id, item_def_id=s.item.item_id, item_count=s.item.count,
                cost_def_id=s.cost.item_id, cost_count=s.cost.count, on_sale=s.on_sale, vip_only=sh.vip_only,
                is_locked=s.is_locked, locked_key=s.locked_key)


def rows(found: list[Grant], now: int) -> dict[str, list[tuple]]:
    """The FIND rows of `found` (field -> keys, first come first listed): the grants running at `now`, daily events
    of the coming days too."""
    out: dict[str, list[tuple]] = {}
    for g in found:
        for r in g.rows:
            if g.running(now) or (r.field == "daily_events" and g.begin < now + AHEAD):
                keys = out.setdefault(r.field, [])
                if r.key not in keys:
                    keys.append(r.key)
    return out


def _granting(gd, item_id: int) -> set[int]:
    """The ids whose grants give `item_id`: itself, and for a character token its character (packs that unlock the
    character itself: Mystic Leap, Sorcery Surge)."""
    return {item_id} | {int(u["id"]) for u in gd.table("unit") if int(u.get("promotionMaterial") or 0) == item_id}


def find_item(session: Session, item_id: int, now: int) -> pb.ItemFindResponse:
    gd = session.game.gamedata
    ids = _granting(gd, item_id)
    found = rows([g for g in item_sources.grants(session.game, now, now + AHEAD) if g.item in ids], now)
    res = pb.ItemFindResponse()
    res.campaigns.extend(campaign_preview(gd, k) for k in found.get("campaigns", ()))
    res.campaigns_with_map_rewards.extend(k[0] for k in found.get("campaigns_with_map_rewards", ()))
    for field in ("daily_events", "scheduled_events"):
        getattr(res, field).extend(pb.EventIdentifier(event_content_id=cid, tier_index=tier)
                                   for cid, tier in found.get(field, ()))
    for field in ("tower_events", "towers"):
        getattr(res, field).extend(pb.ItemFindTower(tower_id=pb.TowerIdentifier(tower_id=t, map_id=m), tower_name=name)
                                   for t, m, name in found.get(field, ()))
    res.tower = bool(res.towers)

    if (ship_ids := {k[0] for k in found.get("shipments", ())}):
        ships, _, _ = inbox_store._shipments(session)
        add_shipments(res, [sh for sh in ships if sh.def_id in ship_ids], item_id)
    if (store_ids := {k[0] for k in found.get("store_items", ())}):
        offered: dict[int, pb.StoreItem] = {}  # the player's store, in its order
        for it in inbox_store._all_items(inbox_store.player_store(session, now)):
            if it.id in store_ids:
                offered.setdefault(it.id, it)
        res.store_items.extend(offered.values())
    res.store = bool(res.store_items)

    for raid_id, tier in found.get("raids", ()):
        res.raids.add(raid_id=pb.RaidIdentifier(raid_id=raid_id, tier_index=tier),
                      raid_name=f"RAID_{raids.RAIDS[raid_id].key}_NAME")
    for flag in FLAGS:
        setattr(res, flag, flag in found)
    if (packs := found.get("pvp_pack")):
        res.pvp_pack, res.pvp_pack_asset = True, packs[0][0]
    res.player_activity_locations.extend(k[0] for k in found.get("player_activity_locations", ()))
    return res


@rpc("item_find", pb.ItemFindRequest)
async def item_find(session: Session, req: pb.ItemFindRequest) -> pb.ItemFindResponse:
    return find_item(session, req.item_id, energy.now_s())
