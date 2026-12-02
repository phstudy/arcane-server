"""item_find: every listed source really grants the item, and its deep link points at served content."""

from __future__ import annotations

from arcane_server.app import GAME
from arcane_server import item_sources
from arcane_server.handlers import campaign, events, inbox_store, passport, raids, special_offers
from arcane_server.proto import serverproto_pb2 as pb

GOLD, GEMS, TRAINING = 13, 31, 26


def game_of(client):
    return client.http.server.app[GAME]


async def find(client, item_id: int) -> pb.ItemFindResponse:
    return await client.call("item_find", pb.ItemFindRequest(item_id=item_id), pb.ItemFindResponse)


def _campaign_item(gd) -> int:
    """A non-currency item dropped by few campaign battles (e.g. character tokens / gear)."""
    battles: dict[int, int] = {}
    for _ident, loot in item_sources._campaign_battles(gd):
        for i in {r.item_id for r in loot if r.loot_tag in item_sources.CAMPAIGN_TAGS}:
            battles[i] = battles.get(i, 0) + 1
    return next(i for i, _ in sorted(battles.items(), key=lambda kv: kv[1]) if i not in (GOLD, GEMS, TRAINING, 30))


async def test_campaign_sources_drop_the_item(client):
    gd = game_of(client).gamedata
    item = _campaign_item(gd)
    res = await find(client, item)
    assert res.campaigns
    for p in res.campaigns:
        ident = campaign.ident_of(p.campaign_identifier)
        campaign.battle_def(gd, ident)  # a real battle the client can navigate to
        loot = campaign.node_loot(gd, ident)
        assert any(r.item_id == item for r in loot)
        assert any(r.item_id == item for r in list(p.possible_reward_ranges) + list(p.first_time_reward_ranges))
        assert all(r.loot_tag == pb.FIRST_TIME_REWARD for r in p.first_time_reward_ranges)
        assert all(r.loot_tag != pb.FIRST_TIME_REWARD for r in p.possible_reward_ranges)
        assert len(p.possible_rewards) == len(p.possible_reward_ranges)


async def test_gold_is_everywhere(client):
    res = await find(client, GOLD)
    assert res.campaigns and res.raids and res.club_war and res.expeditions
    assert res.player_activity_locations
    # raid rows point at real raid tiers
    for r in res.raids:
        info = raids.RAIDS[r.raid_id.raid_id]
        assert 0 <= r.raid_id.tier_index < info.tiers and r.raid_name == f"RAID_{info.key}_NAME"


async def test_event_sources_match_served_events(client):
    game = game_of(client)
    now = events._now()
    daily = events.daily_events(now)
    item = next(r.item_id for e in daily for t in e.tiers for r in t.battle_node.possible_reward_ranges
                if r.item_id not in (GOLD, GEMS, 30))
    res = await find(client, item)
    assert res.daily_events
    served_daily = {e.content_id: e for e in daily}
    for ident in res.daily_events:
        e = served_daily[ident.event_content_id]
        tier = next(t for t in e.tiers if t.id.tier_index == ident.tier_index)
        assert any(r.item_id == item for r in list(tier.battle_node.possible_reward_ranges)
                   + list(tier.reward_chest.possible_rewards))
    # scheduled events: whatever is listed is served right now
    sched = {e.content_id for e in events.served(events.catalog(game), now).events}
    for ident in res.scheduled_events:
        assert ident.event_content_id in sched


async def test_shipment_and_store_sources(client):
    ships = (await client.call("shipments", pb.ShipmentsRequest(), pb.ShipmentsResponse)).shipments
    slot = next(s for sh in ships for s in sh.items if not s.HasField("store_item") and s.item.item_id
                and not s.is_locked and not sh.is_locked)
    sh = next(sh for sh in ships if slot in sh.items)
    res = await find(client, slot.item.item_id)
    assert sh.def_id in res.shipment_def_ids and sh.def_id in res.active_shipment_def_ids
    hit = next(a for a in res.active_shipments if a.id == slot.id)
    assert (hit.shipment_id, hit.item_def_id, hit.item_count, hit.cost_def_id, hit.cost_count) == (
        sh.def_id, slot.item.item_id, slot.item.count, slot.cost.item_id, slot.cost.count)

    # the direct-buy deep link works: buy the slot with its id, then it is no longer offered
    inbox_store.grant_item(game_of(client).player(client.public_id), slot.cost.item_id, slot.cost.count)
    await client.call("buy_shipment_item", pb.BuyShipmentItemRequest(shipment_item_id=hit.id), pb.BuyShipmentItemResponse)
    res2 = await find(client, slot.item.item_id)
    assert all(a.id != slot.id for a in res2.active_shipments)
    assert sh.def_id in res2.shipment_def_ids

    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = next(it for t in store.tabs for it in t.items if it.item_counts)
    item = pack.item_counts[0].item_id
    res3 = await find(client, item)
    assert res3.store and pack.id in {it.id for it in res3.store_items}
    now = events._now()
    granting = {r.key[0] for g in item_sources.grants(game_of(client), now, now + 1, item) for r in g.rows
                if r.field == "store_items"}
    for it in res3.store_items:  # (a Sorcery Surge pack lists no item_counts: its contents are the pack's grants)
        assert it.id in granting
        assert any(c.item_id == item for c in it.item_counts) or not it.item_counts


async def test_unknown_item_has_no_sources(client):
    res = await find(client, 1)
    assert res == pb.ItemFindResponse()


async def test_campaigns_whose_map_chest_gives_the_item(client):
    """A campaign whose map chest (content/campaigns/map_chests.json) can give the item is listed
    (campaigns_with_map_rewards: the FIND popup's map reward row); one whose chests never give it is not."""
    from arcane_server import content_data

    chests = content_data.doc("campaigns/map_chests.json")["chests"]
    giving = {int(c["campaign"]) for c in chests
              if any(int(r["id"]) == GEMS for ch in c["choices"] for r in ch["rewards"])}
    assert giving
    res = await find(client, GEMS)
    assert set(res.campaigns_with_map_rewards) == giving
    assert len(res.campaigns_with_map_rewards) == len(giving)
    assert not (await find(client, 999)).campaigns_with_map_rewards


async def test_passport_level_rewards_of_the_running_season(client):
    """passport_season_level_rewards: the item is a tier reward of the season running now (the row opens the
    season's tiers); not for an item only other seasons give."""
    game = game_of(client)
    slot = passport.current_slot(game, events._now())
    this = {i for level in slot.season.rewards for track in level for i, n in track if n}
    other = {i for s in passport.catalog(game).seasons for level in s.rewards for track in level for i, n in track
             if n} - this
    assert (await find(client, sorted(this)[0])).passport_season_level_rewards
    assert not (await find(client, sorted(other)[0])).passport_season_level_rewards


async def test_towers_of_endurance_rows(client):
    """towers: one ItemFindTower per Towers of Endurance map whose floors or completion give the item."""
    game = game_of(client)
    tower = events.catalog(game).tower_defs[events.STANDARD_TOWER_ID]
    m = tower.maps[0]
    item = next(r.item_id for n in m.nodes for r in n.battle_data.possible_reward_ranges
                if r.item_id not in (GOLD, GEMS, 30) and r.count_max)
    res = await find(client, item)
    assert res.towers and res.tower
    assert all(t.tower_id.tower_id == events.STANDARD_TOWER_ID for t in res.towers)
    assert (m.id.tower_id, m.id.map_id) in {(t.tower_id.tower_id, t.tower_id.map_id) for t in res.towers}


async def test_special_offers_are_store_rows(client):
    """A special offer on sale now is listed in store_items (the client buys it in place), as the player's store
    sells it."""
    game = game_of(client)
    offer = special_offers.active(events._now(), game.settings.toggles)[0].offer.item
    item = offer.item_counts[0].item_id
    res = await find(client, item)
    assert offer.id in {it.id for it in res.store_items} and res.store


async def test_rows_follow_the_one_source_list(client):
    """Every FIND field filled comes from a grant of item_sources running now (no second list)."""
    game = game_of(client)
    now = events._now()
    for item in (GOLD, GEMS, _campaign_item(game.gamedata)):
        res = await find(client, item)
        fields = {r.field for g in item_sources.grants(game, now, now + 3 * 86400, item) for r in g.rows}
        for field in ("campaigns", "scheduled_events", "tower_events", "towers", "raids", "store_items"):
            assert not getattr(res, field) or field in fields, (item, field)
        for flag in ("club_dungeon", "expeditions", "club_war", "arena", "koth", "passport_season_level_rewards"):
            assert getattr(res, flag) == (flag in {r.field for g in item_sources.grants(game, now, now + 1, item)
                                                   for r in g.rows}), (item, flag)


async def test_a_token_finds_the_packs_that_unlock_its_character(client):
    """FIND on a character's token lists the packs that unlock the character itself: Sorcery Surge always (Flynn
    Rider is in the SS I squads), Mystic Leap while on sale for a player who can buy it (level 70)."""
    from datetime import UTC, datetime

    import time_machine

    from arcane_server.handlers import mystic_leap, sorcery_surge

    game = game_of(client)
    units = game.gamedata.by_id("unit")
    flynn = int(units[sorcery_surge.FLYNN]["promotionMaterial"])
    packs = {p.id for p in sorcery_surge.PACKS if sorcery_surge.FLYNN in p.units}
    assert packs and packs <= {it.id for it in (await find(client, flynn)).store_items}

    bundle = mystic_leap.BUNDLES[0]
    token = int(units[bundle.units[0]]["promotionMaterial"])
    with time_machine.travel(datetime(2026, 12, 20, 12, tzinfo=UTC), tick=True):
        assert bundle.id not in {it.id for it in (await find(client, token)).store_items}  # (level < 70)
        game.player(client.public_id).level = mystic_leap.PLAYER_LEVEL
        assert bundle.id in {it.id for it in (await find(client, token)).store_items}
