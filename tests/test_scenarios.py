"""Quick-entry scenarios (scenarios.py): every registered scenario applies cleanly to a fresh account and leaves the
state its `lands` promises, as the client reads it over the protocol; startup refuses what cannot run (unknown names
and params, either setting on the multiplayer profile, the HTTP route off loopback); ARCANE_SCENARIO lands the first
account that logs in; the HTTP route applies one to a chosen account."""

from __future__ import annotations

import dataclasses
import uuid

import pytest

from conftest import GameClient
from arcane_server import scenarios
from arcane_server.app import GAME as GAME_KEY
from arcane_server.app import create_app
from arcane_server.config import load_settings, load_toggles, settings_problems
from arcane_server.content import ContentError
from arcane_server.handlers import clubs, raids
from arcane_server.inventory import item_count
from arcane_server.proto import serverproto_pb2 as pb
from arcane_server.rpc import Session
from test_raids import CLUB_ID, USER_ID

pytestmark = pytest.mark.requires_client_data


async def _pending_raid(c: GameClient) -> list[pb.PendingRaidReward]:
    return list((await c.call("get_pending_raid_rewards", pb.GetPendingRewardsRequest(),
                              pb.GetPendingRewardsResponse)).pending_rewards)


async def _raid_lands(c: GameClient, game) -> None:
    (r,) = await _pending_raid(c)
    assert (r.raid_id, r.tier_index) == (raids.JAFAR, raids.RAIDS[raids.JAFAR].tiers - 1)
    st = raids.load_state(game, clubs.membership(game, c.public_id).club_id, raids.JAFAR)
    assert st["state"] == pb.FINISHED and st["won"] and set(st["damage"]) == {c.public_id}


async def _in_progress_lands(c: GameClient, game) -> None:
    (s,) = (await c.call("get_raid_status", pb.GetRaidStatusRequest(raid_ids=[raids.TITANS]),
                         pb.GetRaidStatusResponse)).raid_status
    assert s.current_state == pb.IN_PROGRESS and s.currently_active_tier_index == 1 and s.attempt_id
    by_battle = {e.battle_index: e for e in s.nonseq_raid_enemies}
    assert sorted(by_battle) == [0, 1, 2, 3]
    assert not by_battle[0].is_alive and by_battle[0].health_percent == 0
    # 40% of each boss's whole health points: a boss whose maximum is not a multiple of 5 is a hair off
    assert all(e.is_alive and e.health_percent == pytest.approx(0.4, abs=1e-3) for e in s.nonseq_raid_enemies if e.battle_index)
    assert s.current_health == pytest.approx(0.3, abs=1e-3)  # one of four battles down, the rest at 40%


async def _expedition_status(c: GameClient) -> pb.ExpeditionStatus:
    return (await c.call("get_expedition_status", pb.ExpeditionStatusRequest(), pb.ExpeditionStatusResponse)).status


async def _floor_chest_lands(c: GameClient, game) -> None:
    s = await _expedition_status(c)
    assert s.started and s.difficulty == 2 and s.highest_unlocked_floor == 2
    (r,) = s.pending_rewards
    assert r.source == pb.EXPEDITION and r.tier_index == 1 and r.title_key == "EXPEDITION_FLOOR_COMPLETE_CHEST_TITLE"
    claimed = await c.call("claim_reward", pb.ExpeditionClaimRewardRequest(id=r.id), pb.ExpeditionClaimRewardResponse)
    assert claimed.inv_delta.items


async def _treasure_room_lands(c: GameClient, game) -> None:
    s = await _expedition_status(c)
    assert s.started and not s.pending_rewards
    # the 3 strongest units are spent today, until the expedition's day ends
    strongest = sorted(game.player(c.public_id).unit_inventory, key=lambda u: (-u.power_rating, u.definition_id))[:3]
    assert list(s.unit_status.consumed_units) == [u.definition_id for u in strongest] and s.unit_status.refresh_time
    layout = (await c.call("get_floor_layout", pb.ExpeditionFloorLayoutRequest(level=0),
                           pb.ExpeditionFloorLayoutResponse)).layout
    (index,) = layout.chest_rooms_with_pending_rewards
    room = next(r for r in layout.rooms if r.index == index)
    res = await c.call("claim_chest_room", pb.ExpeditionClaimChestRoomRequest(x=room.x, y=room.y, floor=0,
                                                                              room_index=index),
                       pb.ExpeditionClaimChestRoomResponse)
    assert res.reward.source == pb.EXPEDITION and res.reward.title_key == "EXPEDITION_CHEST_REWARD"


async def _star_up_lands(c: GameClient, game) -> None:
    before = {u.definition_id: u.rarity for u in game.player(c.public_id).unit_inventory}
    uid = max(game.player(c.public_id).unit_inventory, key=lambda u: u.power_rating).definition_id
    res = await c.call("promote_unit", pb.PromoteUnitRequest(unit_id=uid), pb.PromoteUnitResponse)
    (u,) = [u for u in res.inventory_delta.units if u.definition_id == uid]
    assert u.rarity == before[uid] + 1


async def _campaign_squad_lands(c: GameClient, game) -> None:
    from arcane_server.accounts import GM_CAMPAIGN
    from arcane_server.bonus_loot import GRAND_CAMPAIGN

    p = game.player(c.public_id)
    horned_king = next(int(u["id"]) for u in game.gamedata.table("unit")
                       if u.get("battlePrefab") == "unit_horned_king/u_horned_king")
    (sel,) = [s for s in p.squad_selections if (s.game_mode, s.slot) == (GM_CAMPAIGN, GRAND_CAMPAIGN)]
    assert sel.unit_ids[0] == horned_king and len(sel.unit_ids) == 5 and sel.leader_unit_id == horned_king
    clock_tower = next(int(s["id"]) for s in game.gamedata.table("spell")
                       if s.get("prefab", "").startswith("spell_clock_tower/"))
    assert sel.spell_ids[0] == clock_tower and len(sel.spell_ids) == 2  # the named spell first, granted
    assert any(s.definition_id == clock_tower and s.level == 1 for s in p.spell_inventory)
    (hk,) = [u for u in p.unit_inventory if u.definition_id == horned_king]
    assert hk.gear_tier == 3 and sum(1 for lv in hk.ability_level if lv) >= 3  # its second special unlocks at tier 3
    assert max(hk.ability_level) == 2  # the basic's second level needs tier 3
    # the squad as saved starts the grand campaign's first battle
    ci = pb.CampaignIdentifier(campaign_id=GRAND_CAMPAIGN)
    req = pb.PveBattleStartRequest(campaign_identifier=ci, units=list(sel.unit_ids), spells=list(sel.spell_ids),
                                   leader_unit=sel.leader_unit_id)
    res = await c.call("pve_battle_start", req, pb.PveBattleStartResponse)
    human = pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes).players[1]
    assert [u.definition_id for u in human.squads[0].units] == list(sel.unit_ids)


async def _unit_view_lands(c: GameClient, game) -> None:
    ariel = next(int(u["id"]) for u in game.gamedata.table("unit") if u.get("battlePrefab") == "unit_ariel/u_ariel")
    (u,) = [u for u in game.player(c.public_id).unit_inventory if u.definition_id == ariel]
    assert (u.level, u.gear_tier) == (1, 2) and u.power_rating > 0 and not any(u.gear_slot_equipped)


async def _player_level_lands(c: GameClient, game) -> None:
    from arcane_server.game import lockable_feature_ids

    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    ids = lockable_feature_ids()
    assert p.level == 15 and {ids["UNIT_FAVORITE"], ids["SORCERER_STONE"]} <= set(p.unlocked_features)


async def _level_home_club_lands(c: GameClient, game) -> None:
    await _level_home_lands(c, game)
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert p.club_id and p.club_role >= pb.CO_LEADER_ROLE


async def _level_home_lands(c: GameClient, game) -> None:
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert p.level == 90 and p.daily_login_status.today_claimed
    # nothing to guide, also after the next answer (the server re-evaluates the guides after every request)
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert not p.unlocked_contextual_message_group_ids


async def _benefits_lands(c: GameClient, game) -> None:
    from arcane_server import clock
    from arcane_server.handlers import passport

    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    season = passport.current_slot(game, clock.now()).season
    assert p.vip_expire_timestamp > clock.now() + 6 * 86_400 and p.are_active_benefits_visible
    assert any(i.id == season.passport_item and i.count for i in p.item_inventory), (season.passport_item, season.id, [i.id for i in p.item_inventory])


async def _passport_tier_lands(c: GameClient, game) -> None:
    from arcane_server import clock
    from arcane_server.handlers import passport
    from arcane_server.inventory import grant_item

    slot = passport.current_slot(game, clock.now())
    tier = next((t for t in range(2, len(slot.season.rewards)) if not slot.season.rewards[t][0]), 2)
    session = Session(c.public_id, game)
    assert passport.level_for(passport.catalog(game), item_count(session.player, slot.season.xp_item)) == tier - 1
    grant_item(session.player, slot.season.xp_item, 1)
    d = pb.InventoryDelta()
    passport.apply_level_ups(session, d)
    assert d.passport_season_level_up.HasField("inventory_delta")  # the tier popup needs it


async def _club_war_registration_lands(c: GameClient, game) -> None:
    from arcane_server.handlers import club_war

    war = (await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)).war
    d = club_war.war_def(game)
    assert d["phases"][war.phase]["phaseType"] == "REGISTRATION" and not war.registered_player_ids
    home = await c.call("home_club_war", pb.HomeClubWarRequest(), pb.HomeClubWarResponse)
    assert home.current_phase == war.phase and home.current_phase_end_time == war.phase_end_time
    await c.call("club_war_register_member", pb.ClubWarRegisterMemberRequest(), pb.ClubWarRegisterMemberResponse)
    war = (await c.call("club_war", pb.ClubWarRequest(), pb.ClubWarResponse)).war
    assert list(war.registered_player_ids) == [game.player(c.public_id).id]


async def _tower_auto_complete_lands(c: GameClient, game) -> None:
    """The app offers AUTO COMPLETE on tier I right after clearing it, and the server answers it."""
    from arcane_server.handlers import events
    from test_tower_auto_complete import event_client_sends

    (t,) = events.served(events.catalog(game), events._now()).tower_events
    tid = pb.TowerIdentifier(tower_id=t.content_id, map_id=t.maps[0].id.map_id)
    tower = (await c.call("tower", pb.TowerRequest(towers_def_ids=[t.content_id]), pb.TowerResponse)).towers[0]
    st = (await c.call("tower_status", pb.TowerStatusRequest(towers=[tid]), pb.TowerStatusResponse)).statuses[0]
    m = tower.maps[0]
    assert st.current_node == len(m.nodes) and st.times_completed == 1
    assert event_client_sends(m, st, item_count(game.player(c.public_id), m.auto_complete_cost_id))
    res = await c.call("tower_event_auto_win", pb.TowerEventAutoWinRequest(id=tid), pb.TowerEventAutoWinResponse)
    assert res.inventory_delta.items


async def _tower_restart_lands(c: GameClient, game) -> None:
    """Tier I cleared (AUTO COMPLETE lit), tier II on floor 3 with a hero defeated; restarting tier I puts both on
    floor 1, AUTO COMPLETE still lit on tier I, and no hero state (the defeat) left on tier II."""
    from arcane_server.handlers import events

    (t,) = events.served(events.catalog(game), events._now()).tower_events
    one, two = (pb.TowerIdentifier(tower_id=t.content_id, map_id=m.id.map_id) for m in t.maps[:2])

    async def status(tid):
        return (await c.call("tower_status", pb.TowerStatusRequest(towers=[tid]), pb.TowerStatusResponse)).statuses[0]

    st1, st2 = await status(one), await status(two)
    assert st1.times_completed == 1 and st1.auto_complete_enabled and st1.claimed_progression_loot
    assert st2.current_node == 2
    defeated = [s.definition_id for s in st2.unit_states if not s.is_enemy and s.definition_id and not s.is_alive]
    assert defeated
    await c.call("refresh_tower", pb.RefreshTowerRequest(id=one), pb.RefreshTowerResponse)
    st1, st2 = await status(one), await status(two)
    assert (st1.current_node, st2.current_node) == (0, 0) and st1.auto_complete_enabled
    assert not [s for s in st2.unit_states if not s.is_enemy]


async def _special_offer_sold_out_lands(c: GameClient, game) -> None:
    import time

    from client_model import purchase_limited, store_bottom_label

    store = await c.call("store", pb.StoreRequest(), pb.StoreResponse)
    [tab] = [t for t in store.tabs if t.item_size == pb.SPECIAL_OFFER_STORE_ITEM_SIZE and t.items
             and any(store_bottom_label(it) == "OUT OF STOCK" for it in t.items)]
    it = next(it for it in tab.items if store_bottom_label(it) == "OUT OF STOCK")
    assert purchase_limited(it.purchase_limits, time.time())
    res = await c.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=it.id))
    assert res.response_code != pb.OK


async def _members_lands(c: GameClient, game) -> None:
    from arcane_server.handlers import clubs

    s = await _expedition_status(c)
    assert s.started and s.floor_progress[0] > 0
    club_id = clubs.membership(game, c.public_id).club_id
    ai = set(clubs.server_played_members(game, club_id))
    layout = (await c.call("get_floor_layout", pb.ExpeditionFloorLayoutRequest(level=0),
                           pb.ExpeditionFloorLayoutResponse)).layout
    winners = set()
    for r in layout.rooms:
        if r.type == pb.BATTLE and r.visibility != pb.LOCKED:
            info = await c.call("get_room_info", pb.ExpeditionGetRoomInfoRequest(level=0, x=r.x, y=r.y),
                                pb.ExpeditionGetRoomInfoResponse)
            winners |= {b.completed_player.id for b in info.battle_room.battles if b.completed}
    assert winners and winners <= ai
    lb = await c.call("get_expedition_leaderboard", pb.GetExpeditionLeaderboardRequest(),
                      pb.GetExpeditionLeaderboardResponse)
    assert any(e.player.id in ai and e.current_score > 0 for e in lb.leaderboard)


async def _inbox_claimed_mail_lands(c: GameClient, game) -> None:
    async def listed() -> set[str]:
        inbox = await c.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
        return {m.id for m in inbox.messages if m.id.startswith("scenario-inbox:")}

    assert len(await listed()) == 3 + 3  # all mail: the claimed ones too
    s = game.settings
    game.settings = dataclasses.replace(s, toggles=dataclasses.replace(s.toggles, inbox_reward_mail_only=True))
    try:
        assert await listed() == {"scenario-inbox:to-claim"}
    finally:
        game.settings = s


async def _arena_pack_lands(c, game) -> None:
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    a = next(a for a in p.activities if a.definition_id == 8030963971435510)  # constants.playerActivities.dailyPvp
    assert (a.current_value, a.required_value) == (7, 10) and p.level >= 27


# Every scenario: a spec to apply (its required params) and what the client then finds. A new scenario adds its row.
LANDS = {
    "raid-reward": ("raid-reward:raid=jafar", _raid_lands),
    "raid-in-progress": ("raid-in-progress:raid=titans,tier=2,health=40,defeated=1", _in_progress_lands),
    "expedition-floor-chest": ("expedition-floor-chest:difficulty=3,floor=2", _floor_chest_lands),
    "expedition-treasure-room": ("expedition-treasure-room:spent=3", _treasure_room_lands),
    "expedition-members": ("expedition-members:difficulty=2,hours=48", _members_lands),
    "unit-star-up": ("unit-star-up", _star_up_lands),
    "campaign-squad": ("campaign-squad:units=horned_king,gear=3,spells=clock_tower", _campaign_squad_lands),
    "unit-view": ("unit-view:unit=ariel,tier=2", _unit_view_lands),
    "player-level": ("player-level:level=15", _player_level_lands),
    "level-home": ("level-home:level=90", _level_home_lands),
    "level-home-club": ("level-home-club:level=90", _level_home_club_lands),
    "benefits": ("benefits", _benefits_lands),
    "passport-tier": ("passport-tier", _passport_tier_lands),
    "club-war-registration": ("club-war-registration", _club_war_registration_lands),
    "tower-auto-complete": ("tower-auto-complete", _tower_auto_complete_lands),
    "tower-restart": ("tower-restart", _tower_restart_lands),
    "special-offer-sold-out": ("special-offer-sold-out", _special_offer_sold_out_lands),
    "inbox-claimed-mail": ("inbox-claimed-mail:claimed=3", _inbox_claimed_mail_lands),
    "arena-pack": ("arena-pack:stars=7", _arena_pack_lands),
}


def _in_a_tower_event(monkeypatch, game) -> None:
    """Pin the handler clocks to a time a tower event runs (the weekly calendar has days without one)."""
    from arcane_server.handlers import events
    from test_events import first_time, pin_clocks

    pin_clocks(monkeypatch, first_time(events.catalog(game), lambda ws: any(w.lane == "tower" for w in ws)))


# what a scenario needs of the calendar before it applies (a fixed time, not the day the suite runs)
CALENDAR = {"tower-auto-complete": _in_a_tower_event, "tower-restart": _in_a_tower_event}


def test_every_scenario_has_a_check():
    assert set(LANDS) == set(scenarios.SCENARIOS)
    for name, sc in scenarios.SCENARIOS.items():
        assert sc.doc and sc.lands and scenarios.parse(LANDS[name][0])[0] is sc


@pytest.mark.parametrize("name", sorted(scenarios.SCENARIOS))
async def test_every_scenario_applies_to_a_fresh_account(aiohttp_client, settings, monkeypatch, name):
    # a brand-new account, still in the tutorial at level 1, in no club
    server = await aiohttp_client(create_app(dataclasses.replace(
        settings, toggles=dataclasses.replace(settings.toggles, skip_tutorial=False))))
    game = server.app[GAME_KEY]
    if name in CALENDAR:
        CALENDAR[name](monkeypatch, game)
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    spec, lands = LANDS[name]
    assert scenarios.apply(game, c.public_id, spec)
    await lands(c, game)


@pytest.mark.parametrize("tz", ["Etc/GMT+12", "Pacific/Kiritimati"])
async def test_a_scenario_runs_in_the_players_day(aiohttp_client, settings, tz):
    """Daily state is the player's own day (the requests that read it run in the player's timezone): an expedition's
    spent units, applied far from UTC, are still spent when the player asks (one of the two zones is another day than
    UTC at any hour)."""
    server = await aiohttp_client(create_app(settings))
    game = server.app[GAME_KEY]
    c = GameClient(server, "test-" + uuid.uuid4().hex)
    await c.login()
    game._timezones[c.public_id] = tz  # as a login from that zone keeps it
    scenarios.apply(game, c.public_id, "expedition-treasure-room:spent=2")
    s = await _expedition_status(c)
    assert len(s.unit_status.consumed_units) == 2


async def test_raid_in_progress_fields_a_squad(aiohttp_client, settings):
    """squad=N: a fresh account's five strongest units meet the tier's stars / gear (Titans tier 2: 7 stars) at level N
    at least, so its raid_battle_start is accepted (without it a fresh account fails the requirement)."""
    server = await aiohttp_client(create_app(settings))
    game = server.app[GAME_KEY]
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    scenarios.apply(game, c.public_id, "raid-in-progress:raid=titans,tier=2")
    best = sorted(game.player(c.public_id).unit_inventory, key=lambda u: (-u.power_rating, u.definition_id))[:5]
    (s,) = (await c.call("get_raid_status", pb.GetRaidStatusRequest(raid_ids=[raids.TITANS]),
                         pb.GetRaidStatusResponse)).raid_status
    req = pb.RaidBattleStartRequest(raid=pb.RaidIdentifier(raid_id=raids.TITANS, tier_index=1),
                                    units=[u.definition_id for u in best], attempt_id=s.attempt_id, battle_index=1)
    assert (await c.call_raw("raid_battle_start", req)).response_code == pb.RAID_REQUIREMENT_FAILED_ERROR
    scenarios.apply(game, c.public_id, "raid-in-progress:raid=titans,tier=2,squad=30")
    units = {u.definition_id: u for u in game.player(c.public_id).unit_inventory}
    assert all((units[i].rarity, units[i].level) >= (7, 30) and units[i].ability_level[0] >= 1 for i in req.units)
    (s,) = (await c.call("get_raid_status", pb.GetRaidStatusRequest(raid_ids=[raids.TITANS]),
                         pb.GetRaidStatusResponse)).raid_status
    req.attempt_id = s.attempt_id
    start = await c.call("raid_battle_start", req, pb.RaidBattleStartResponse)
    assert start.bootstrap_bytes


async def test_raid_in_progress_members_hit_the_flagged_titan(aiohttp_client, settings):
    """members_hit / target: the other members' damage, through the server's own code, on the flagged battle (Rock
    Titan): its heads take it and its body follows them, so the titan is still standing."""
    server = await aiohttp_client(create_app(settings))
    game = server.app[GAME_KEY]
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    club = scenarios._club(game, game.player(c.public_id))
    scenarios.apply(game, c.public_id, "raid-in-progress:raid=titans,members_hit=15,target=4")
    st = raids.load_state(game, club, raids.TITANS)
    groups = {bi: raids._group_health(st["enemies"], bi) for bi in range(4)}
    assert groups[0] == groups[1] == groups[2] == 1.0 and 0.0 < groups[3] < 1.0
    body = next(e for e in st["enemies"] if e["def"] in raids._display_units())
    assert body["hp"] > raids.DEAD


@pytest.mark.parametrize("spec, params", [
    ("raid-reward:raid=ursula", {"raid": raids.URSULA, "tier": 6, "chests": 1}),
    ("raid-reward:raid=titans,tier=2,chests=3", {"raid": raids.TITANS, "tier": 2, "chests": 3}),
    (" raid-reward: raid=jafar , tier=1 ", {"raid": raids.JAFAR, "tier": 1, "chests": 1}),
    ("raid-in-progress:raid=titans", {"raid": raids.TITANS, "tier": 1, "health": 100, "defeated": 0, "squad": 0,
                                      "members_hit": 0, "target": 0}),
    ("expedition-treasure-room", {"difficulty": 1, "floor": 1, "spent": 0}),
    ("unit-star-up:unit=12", {"unit": 12}),
    ("campaign-squad:units=Horned_King+mickey_mouse", {"units": ("horned_king", "mickey_mouse"), "gear": 1,
                                                       "spells": ()}),
    ("campaign-squad:units=ariel,spells=Clock_Tower", {"units": ("ariel",), "gear": 1, "spells": ("clock_tower",)}),
    ("unit-view:unit=Ariel", {"unit": "ariel", "level": 1, "tier": 1}),
])
def test_parse_fills_defaults(spec, params):
    assert scenarios.parse(spec)[1] == params


@pytest.mark.parametrize("spec, says", [
    ("raid-chest", "unknown scenario 'raid-chest'"),
    ("raid-reward", "raid (ursula | titans | jafar) is required"),
    ("raid-reward:raid=mulan", "must be one of ursula, titans, jafar"),
    ("raid-reward:raid=titans,tier=6", "tier must be 1..5"),
    ("raid-reward:raid=ursula,tier=0", "tier (1-based"),
    ("raid-reward:raid=ursula,level=3", "'level=3' is not one of raid=..., tier=..., chests=..."),
    ("raid-reward:raid=ursula,raid=jafar", "raid given twice"),
    ("expedition-floor-chest:floor=6", "floor (1-based floor, 1..5"),
    ("campaign-squad:units=a+b+c+d+e+f", "1..5 unit names joined by +"),
])
def test_startup_refuses_a_bad_scenario(settings, spec, says):
    problems = settings_problems(dataclasses.replace(settings, scenario=spec))
    assert len(problems) == 1 and problems[0].startswith("ARCANE_SCENARIO: ") and says in problems[0], problems
    with pytest.raises(ContentError, match="ARCANE_SCENARIO"):
        create_app(dataclasses.replace(settings, scenario=spec))


def test_multiplayer_never_runs_a_scenario(settings):
    mp = dataclasses.replace(settings, profile="multiplayer", toggles=load_toggles("multiplayer", {}), host="127.0.0.1")
    for field, value in (("scenario", "raid-reward:raid=ursula"), ("scenario_route", True)):
        problems = settings_problems(dataclasses.replace(mp, **{field: value}))
        assert any("multiplayer profile never runs one" in p for p in problems), problems


def test_the_route_is_loopback_only(settings):
    assert any("ARCANE_SCENARIO_ROUTE needs a loopback ARCANE_HOST" in p
               for p in settings_problems(dataclasses.replace(settings, host="0.0.0.0", scenario_route=True)))
    assert settings_problems(dataclasses.replace(settings, host="127.0.0.1", scenario_route=True)) == []


def test_off_by_default(monkeypatch):
    for k in ("ARCANE_SCENARIO", "ARCANE_SCENARIO_ROUTE"):
        monkeypatch.delenv(k, raising=False)
    s = load_settings()
    assert (s.scenario, s.scenario_route) == ("", False)
    monkeypatch.setenv("ARCANE_SCENARIO", "raid-reward:raid=titans")
    monkeypatch.setenv("ARCANE_SCENARIO_ROUTE", "1")
    s = load_settings()
    assert (s.scenario, s.scenario_route) == ("raid-reward:raid=titans", True)


async def _login(server, public_id: str | None = None) -> GameClient:
    anon = "test-" + uuid.uuid4().hex
    if public_id:
        server.app[GAME_KEY].db.create_account(anon, public_id=public_id)
    return await GameClient(server, anon).login()


@pytest.mark.parametrize("raid, tier, chests", [("ursula", 6, 1), ("jafar", 3, 2), ("titans", 5, 1)])
async def test_startup_scenario_lands_the_first_login(aiohttp_client, settings, raid, tier, chests):
    server = await aiohttp_client(create_app(dataclasses.replace(
        settings, scenario=f"raid-reward:raid={raid},tier={tier},chests={chests}")))
    game = server.app[GAME_KEY]
    raid_id = scenarios._raid_ids()[raid]
    game.db.create_account(anon := "test-" + uuid.uuid4().hex, public_id=USER_ID)
    clubs.save_club(game, pb.Club(id=CLUB_ID, name="Test Club", created_timestamp=1_600_000_000))
    clubs._set_member(game, clubs.Member(USER_ID, CLUB_ID, pb.LEADER_ROLE, 1_600_000_000, 0))
    home_club = clubs.membership(game, USER_ID)
    member = await GameClient(server, anon).login()  # an account in a club: its own club wins the raid
    rewards = await _pending_raid(member)
    assert [(r.raid_id, r.tier_index) for r in rewards] == [(raid_id, tier - 1)] * chests
    assert len({r.id for r in rewards}) == chests
    club_id = clubs.membership(game, USER_ID).club_id
    assert home_club is None or club_id == home_club.club_id
    st = raids.load_state(game, club_id, raid_id)
    assert st["state"] == pb.FINISHED and st["won"] and st["tier"] == tier - 1 and st["unlocked"] >= tier
    # once per process: neither a second login nor another account gets more
    await member.ws.close()
    member = await GameClient(server, member.anon_id).login()
    assert len(await _pending_raid(member)) == chests
    assert await _pending_raid(await _login(server)) == []
    # the chest opens like a real one
    res = await member.call("claim_pending_raid_reward", pb.ClaimRewardRequest(reward_id=rewards[0].id),
                            pb.ClaimRewardResponse)
    assert len(res.inventory_delta.items) == raids.card_count(raids.RAIDS[raid_id], tier - 1)


async def test_http_route(aiohttp_client, settings):
    off = await aiohttp_client(create_app(settings))
    assert (await off.get("/scenarios")).status != 200
    assert (await off.post("/scenarios/apply", json={"scenario": "unit-star-up", "player": "X"})).status != 200
    server = await aiohttp_client(create_app(dataclasses.replace(settings, host="127.0.0.1", scenario_route=True)))
    listed = await (await server.get("/scenarios")).json()
    assert [s["name"] for s in listed] == list(scenarios.SCENARIOS)
    assert listed[0]["params"]["raid"] == "ursula | titans | jafar" and listed[0]["lands"]
    c = await _login(server)
    r = await server.post("/scenarios/apply", json={"scenario": "expedition-floor-chest:floor=2", "anon_id": c.anon_id})
    body = await r.json()
    assert r.status == 200 and body["player"] == c.public_id, body
    assert body["lands"] == scenarios.SCENARIOS["expedition-floor-chest"].lands
    (reward,) = (await _expedition_status(c)).pending_rewards
    assert reward.tier_index == 1
    for bad, says in (({"scenario": "nope", "player": c.public_id}, "unknown scenario"),
                      ({"scenario": "unit-star-up", "player": "FFFFFFFF"}, "no account FFFFFFFF"),
                      ({"scenario": "unit-star-up", "anon_id": "never-seen"}, "log in once first"),
                      ({"player": c.public_id}, "body must be")):
        r = await server.post("/scenarios/apply", json=bad)
        assert r.status == 400 and says in (await r.json())["error"], bad
