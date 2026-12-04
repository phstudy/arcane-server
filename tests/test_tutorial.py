"""The original new-player tutorial (arcane_server.tutorial): a fresh account plays it from the tutorial battle on."""

from __future__ import annotations

import dataclasses
import math
import uuid

import pytest
from conftest import GameClient

from arcane_server import accounts, energy, map_chests, raid_kits, script_minions, tutorial
from arcane_server import game as g
from arcane_server.app import GAME
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.handlers import campaign as hc
from arcane_server.inventory import item_count
from arcane_server.proto import serverproto_pb2 as pb

GRAND = tutorial.GRAND
TUTORIAL_BATTLE = (2139267812220316, 0, 0, 0)
HOME_HINT = 5371810084667735  # CM_TUTORIAL_HOMEVIEW
STORE_HINT = 1621154466232636  # pointer to the store's tutorial pack
SULLEY_HINT = 8238474010108881  # CM_TUTORIAL_UNLOCK_SULLEY
TAKE_SULLEY = 2808764119498648  # CM_TUTORIAL_BATTLE_1A
PLAYER_LEVEL_HINT = 6948011850237400
GRAND_MAP1_CHEST = 61965348936191


@pytest.fixture(autouse=True)
def _real_new_accounts(monkeypatch):
    monkeypatch.setattr(g, "NEW_ACCOUNT_ALL_UNITS", False)


@pytest.fixture
def settings(tmp_path):
    s = load_settings()
    return dataclasses.replace(s, db_path=tmp_path / "test.sqlite3", seed_player=None,
                               toggles=dataclasses.replace(s.toggles, skip_tutorial=False))


def game(client):
    return client.http.app[GAME]


def player(client) -> pb.Player:
    return game(client).player(client.public_id)


def ident(t) -> pb.CampaignIdentifier:
    return pb.CampaignIdentifier(campaign_id=t[0], map_index=t[1], node_index=t[2], battle_index=t[3])


def stars(p: pb.Player) -> dict[tuple, int]:
    return {(c.campaign_identifier.campaign_id, c.campaign_identifier.map_index, c.campaign_identifier.node_index,
             c.campaign_identifier.battle_index): c.star_level for c in p.campaign_progress}


def cm_updates(env: pb.ResponseEnvelope) -> tuple[set[int], set[int]]:
    unlocked, done = set(), set()
    for m in env.dynamic_messages:
        if m.type == pb.CONTEXTUAL_MESSAGE_UNLOCK_DYNAMIC_MESSAGE:
            msg = pb.ContextualMessageUnlockedMessage.FromString(m.payload)
            unlocked |= set(msg.unlocked_message_group_ids)
            done |= set(msg.auto_completed_existing_message_group_ids)
    return unlocked, done


def activity(p: pb.Player, aid: int) -> pb.PlayerActivity | None:
    return next((a for a in p.activities if a.definition_id == aid), None)


async def battle(client, t, units: list[int], win: bool = True) -> pb.PveBattleEndResponse:
    await client.call("pve_battle_start", pb.PveBattleStartRequest(campaign_identifier=ident(t), units=units,
                                                                   leader_unit=units[0]), pb.PveBattleStartResponse)
    return await client.call("pve_battle_end", pb.PveBattleEndRequest(win=win, star_level=3 if win else 0),
                             pb.PveBattleEndResponse)


async def dismiss(client, gid: int) -> pb.ResponseEnvelope:
    res = await client.call_raw("dismiss_contextual_message", pb.DismissContextualMessageRequest(message_group_id=gid))
    assert res.response_code == pb.OK
    return res


# --- a fresh account --------------------------------------------------------------------------------------------


async def test_fresh_account_starts_before_the_tutorial_battle(client):
    res = await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = res.player
    assert {u.definition_id for u in p.unit_inventory} == {tutorial.MICKEY, tutorial.ARIEL}
    assert not p.spell_inventory
    # the client enters the tutorial battle: feature TUTORIAL_BATTLE unlocked, no stars on the tutorial battle
    ids = g.lockable_feature_ids()
    assert ids["TUTORIAL_BATTLE"] in p.unlocked_features
    assert stars(p).get(TUTORIAL_BATTLE, 0) == 0
    assert not any(s for k, s in stars(p).items() if k[0] == GRAND)  # nothing of Grand Campaign completed
    # onboarding-locked features stay locked until the training is complete
    assert ids["PVE_RETREAT"] not in p.unlocked_features and ids["BATTLE_VICTORY_NAV_BUTTONS"] not in p.unlocked_features
    assert item_count(p, 13) == 1_500 and item_count(p, 31) == 0
    # the first tutorial hint, plus the view tips without an unlock requirement (as in the game,
    # e.g. club dungeon tips that were never shown)
    gd = game(client).gamedata
    no_req = {int(x["id"]) for x in gd.table("contextualMessageGroup") if not x.get("unlockRequirement")}
    assert HOME_HINT in p.unlocked_contextual_message_group_ids
    assert set(p.unlocked_contextual_message_group_ids) <= no_req
    # quests: only TUTORIAL_QUEST_COMPLETE; the first map's chest is there, unclaimed
    assert activity(p, tutorial.TUTORIAL_ACTIVITY_ID).required_value == 6
    assert not [a for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY]
    chest = activity(p, GRAND_MAP1_CHEST)
    assert all(c.preview_asset for a in p.activities for c in a.reward_choices)  # the client crashes on empty ones
    assert chest.type == pb.LIFETIME_CHOOSE_REWARD_PLAYER_ACTIVITY and (chest.current_value, chest.required_value) == (0, 6)
    assert p.age_gate_status == pb.PASSED_AGE_GATE


async def test_tutorial_flow_through_grand_1a(client):
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    # tutorial battle with the loaned heroes: 7,500 Grand Coins, nothing of Grand Campaign completed
    end = await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd))
    assert {i.id: i.count for i in end.inventory_delta.items} == {tutorial.GRAND_COINS: 7_500}
    p = player(client)
    assert stars(p)[TUTORIAL_BATTLE] == 3
    assert not any(s for k, s in stars(p).items() if k[0] == GRAND)
    # home hint -> store hint
    unlocked, _ = cm_updates(await dismiss(client, HOME_HINT))
    assert unlocked == {STORE_HINT}
    # the store holds the tutorial pack; buying it gives Sulley's 10 tokens
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = next(it for t in store.tabs for it in t.items if it.id == tutorial.TUTORIAL_PACK_ID)
    assert (pack.cost.item_id, pack.cost.count) == tutorial.TUTORIAL_PACK_COST
    buy = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=tutorial.TUTORIAL_PACK_ID))
    assert buy.response_code == pb.OK
    assert item_count(player(client), tutorial.SULLEY_TOKENS) == 10
    assert item_count(player(client), tutorial.GRAND_COINS) == 2_500
    assert SULLEY_HINT in cm_updates(buy)[0]
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    assert not any(it.id == tutorial.TUTORIAL_PACK_ID for t in store.tabs for it in t.items)
    await dismiss(client, STORE_HINT)
    # unlock Sulley -> CM_TUTORIAL_BATTLE_1A
    r = await client.call_raw("promote_unit", pb.PromoteUnitRequest(unit_id=tutorial.SULLEY))
    assert r.response_code == pb.OK and TAKE_SULLEY in cm_updates(r)[0]
    await dismiss(client, SULLEY_HINT)
    # Grand 1-A: only 1-A is completed, 1-B opens; its hints complete / the next one unlocks
    end = await battle(client, (GRAND, 0, 0, 0), [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY])
    env = client.last_envelope
    unlocked, done = cm_updates(env)
    assert TAKE_SULLEY in done and PLAYER_LEVEL_HINT in unlocked
    p = player(client)
    grand = {k: s for k, s in stars(p).items() if k[0] == GRAND and k[1] == 0}
    assert grand[(GRAND, 0, 0, 0)] == 3 and grand[(GRAND, 0, 1, 0)] == 0
    assert all(s == 0 for k, s in grand.items() if k != (GRAND, 0, 0, 0))
    assert activity(p, tutorial.TUTORIAL_ACTIVITY_ID).current_value == 1
    assert activity(p, GRAND_MAP1_CHEST).current_value == 1


FROLLO_SOLDIER = 1477612890596684
GD_FROLLO_SOLDIER = 167476364809752  # gamedata SPAWNED_ADD FROLLO_SOLDIER_UNIT_NAME: a minion's own base stats


def _enemies(res: pb.PveBattleStartResponse) -> list[pb.BattleLib_Bootstrap.Unit]:
    bs = pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes)
    return [u for p in bs.players if not p.is_human for sq in p.squads for u in sq.units]


async def test_tutorial_and_early_grand_enemies_have_their_level_stats(client):
    """Phone report "tutorial is far too hard": the minions were high-level units shrunk by level only, which
    kept their gear (Frollo's Soldier of the tutorial battle had 102 offense / 123 health, twice Mickey's offense).
    At level 1, gear tier 0-1 a minion has its base stats (gamedata's Frollo's Soldier: 50 / 4 / 71); the tutorial
    battle is fought at full strength, as every tutorial battle."""
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    heroes = tutorial.tutorial_units(gd)
    start = pb.PveBattleStartRequest(campaign_identifier=ident(TUTORIAL_BATTLE), units=heroes, leader_unit=heroes[0])
    enemies = _enemies(await client.call("pve_battle_start", start, pb.PveBattleStartResponse))
    base = gd.by_id("unit")[GD_FROLLO_SOLDIER]["baseStats"]
    assert [u.definition_id for u in enemies] == [FROLLO_SOLDIER] * 2  # measured on the device
    assert all((u.level, u.offense, u.defense, u.health) == (1, base["offense"], base["defense"], base["health"])
               for u in enemies)
    await client.call("pve_battle_end", pb.PveBattleEndRequest(win=True, star_level=3), pb.PveBattleEndResponse)
    # Grand 1-A with Mickey + Ariel: no enemy hits harder than a level-1 hero, every enemy is level 1
    mickey = next(u for u in player(client).unit_inventory if u.definition_id == tutorial.MICKEY)
    start = pb.PveBattleStartRequest(campaign_identifier=ident((GRAND, 0, 0, 0)), units=heroes, leader_unit=heroes[0])
    enemies = _enemies(await client.call("pve_battle_start", start, pb.PveBattleStartResponse))
    assert len(enemies) == 5 and all(u.level == 1 for u in enemies)
    assert max(u.offense for u in enemies) <= mickey.offense
    assert all(u.health <= mickey.health for u in enemies)


async def _start(client, t, squad, spells=()) -> pb.BattleLib_Bootstrap:
    start = pb.PveBattleStartRequest(campaign_identifier=ident(t), units=squad, leader_unit=squad[0], spells=spells)
    return pb.BattleLib_Bootstrap.FromString(
        (await client.call("pve_battle_start", start, pb.PveBattleStartResponse)).bootstrap_bytes)


def _davy(bs: pb.BattleLib_Bootstrap) -> pb.BattleLib_Bootstrap.Unit:
    return next(u for p in bs.players if not p.is_human for sq in p.squads for u in sq.units
                if u.name_key == "DAVY_JONES_UNIT_NAME")


def _enemy_units(bs: pb.BattleLib_Bootstrap) -> list[pb.BattleLib_Bootstrap.Unit]:
    return [u for p in bs.players if not p.is_human for sq in p.squads for u in sq.units]


def _hit(u: pb.BattleLib_Bootstrap.Unit, defense: int) -> int:
    """Damage of `u`'s basic attack on a hero of `defense` (CLAUDE.md, battleScript: max(1, floor(raw - defense)),
    no type / category advantage, no pierce, no crit); raw is its first balance var, or its offense without one."""
    v = u.abilities[0].balance_vars if u.abilities else []
    return max(1, math.floor((v[0] if v and v[0] >= 5 else u.offense) - defense))


async def test_tutorial_battles_fight_the_original_enemies_at_full_strength(client, monkeypatch):
    """The tutorial's battles are not eased (measured on the device): an archer of the tutorial battle hits Mickey
    (defense 12) for 38, a Grand 1-A hyena hits Sulley (defense 25) for 25, their full offense of 50. Every onboarding
    battle (the tutorial battle, Grand 1-A..1-F, the onboarding event's first tier) is the same during the tutorial as
    after it."""
    gd = game(client).gamedata
    monkeypatch.setattr(energy, "spend", lambda *a, **k: None)  # every battle is started twice
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.SULLEY, tutorial.HOOK], open_battles=[(GRAND, 0, n, 0) for n in range(6)])
    fights = [(TUTORIAL_BATTLE, tutorial.tutorial_units(gd))] + [
        ((GRAND, 0, n, 0), [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY] + ([tutorial.HOOK] if n == 5 else []))
        for n in range(6)]
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]

    async def aladdin() -> pb.BattleLib_Bootstrap:
        res = await client.call("event_battle_start", pb.EventBattleStartRequest(
            event_id=pb.EventIdentifier(event_content_id=tutorial.ALADDIN_EVENT, tier_index=0), units=squad,
            leader_unit=squad[0]), pb.EventBattleStartResponse)
        return pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes)

    during = [await _start(client, t, units) for t, units in fights]
    await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    during.append(await aladdin())
    hero = {u.name_key: u for p in during[1].players if p.is_human for sq in p.squads for u in sq.units}
    assert {_hit(u, hero["SORCERERSAPPRENTICEMICKEY_UNIT_NAME"].defense) for u in _enemy_units(during[0])} == {38}
    hyenas = [u for u in _enemy_units(during[1]) if u.name_key == "HYENA_UNIT_NAME"]
    assert {_hit(u, hero["SULLEY_UNIT_NAME"].defense) for u in hyenas} == {25}
    st = tutorial.state(game(client), client.public_id)
    st.onboarded = True
    tutorial.save_state(game(client), client.public_id, st)
    after = [await _start(client, t, units) for t, units in fights] + [await aladdin()]
    for d, a in zip(during, after, strict=True):
        assert _enemy_units(d) == _enemy_units(a)


COBRA_GUARDIAN, COBRA_VICIOUS = 541339423403349, 1494696548715032
GOLDEN_CAVE_GUARDIAN = 1203141047063960


@pytest.mark.parametrize(("tier", "waves"), [
    # two waves of cobras, no Jafar, no boss intro (measured on the device)
    (0, [{COBRA_GUARDIAN: 2, COBRA_VICIOUS: 1}, {COBRA_GUARDIAN: 2, COBRA_VICIOUS: 2}]),
    # the cobras with a golden cave guardian
    (1, [{COBRA_GUARDIAN: 1, GOLDEN_CAVE_GUARDIAN: 1, COBRA_VICIOUS: 1},
         {COBRA_VICIOUS: 2, COBRA_GUARDIAN: 1, GOLDEN_CAVE_GUARDIAN: 1}]),
])
async def test_aladdin_event_first_tiers_have_the_measured_waves(client, tier, waves):
    """The onboarding event's tiers I and II as measured on the device (each enemy at level 4); before, both were a
    generated three-wave split with Jafar and the menacing cave guardians."""
    from collections import Counter

    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.SULLEY, tutorial.HOOK])
    p = player(client)
    if tier:
        p.event_progress.add(id=pb.EventIdentifier(event_content_id=tutorial.ALADDIN_EVENT), star_count=3)
        game(client).save(client.public_id)
    await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]
    res = await client.call("event_battle_start", pb.EventBattleStartRequest(
        event_id=pb.EventIdentifier(event_content_id=tutorial.ALADDIN_EVENT, tier_index=tier), units=squad,
        leader_unit=squad[0]), pb.EventBattleStartResponse)
    bs = pb.BattleLib_Bootstrap.FromString(res.bootstrap_bytes)
    got = [Counter(u.definition_id for u in sq.units) for p in bs.players if not p.is_human for sq in p.squads]
    assert got == [Counter(w) for w in waves]
    assert all(u.level == 4 for u in _enemy_units(bs))
    # every special is aimed as its class acts: the Guardian Cobra's taunt strikes an enemy (sent self-only, the
    # cobra struck itself for about half its health)
    for u in _enemy_units(bs):
        if u.definition_id == COBRA_GUARDIAN:
            taunt = next(a for a in u.abilities if a.id == 1)
            assert (taunt.target_enemy, taunt.target_ally, taunt.target_self) == (True, False, False)
    src = raid_kits.script(game(client).gamedata)
    assert [p for u in _enemy_units(bs) for p in script_minions.target_problems(src, u)] == []


async def test_store_step_can_always_finish(client):
    """The store step points only at the tutorial pack's buy button: the pack costs at most what the player has, and
    the step is done once bought even if the client restarts before it dismissed the step."""
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd))
    await dismiss(client, HOME_HINT)
    p = player(client)
    next(i for i in p.item_inventory if i.id == tutorial.GRAND_COINS).count = 1_200  # spent elsewhere
    game(client).save(client.public_id)
    store = await client.call("store", pb.StoreRequest(), pb.StoreResponse)
    pack = next(it for t in store.tabs for it in t.items if it.id == tutorial.TUTORIAL_PACK_ID)
    assert (pack.cost.item_id, pack.cost.count) == (tutorial.GRAND_COINS, 1_200)
    buy = await client.call_raw("buy_store_item", pb.BuyStoreItemRequest(store_item_id=tutorial.TUTORIAL_PACK_ID))
    assert buy.response_code == pb.OK
    assert STORE_HINT in cm_updates(buy)[1] and STORE_HINT in tutorial.state(game(client), client.public_id).completed


async def test_event_step_is_done_when_the_event_is_activated(client):
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = player(client)
    p.unlocked_contextual_message_group_ids.append(tutorial.ALADDIN_EVENT_STEP)
    game(client).save(client.public_id)
    await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    env = await client.call_raw("activate_event_group",
                                pb.ActivateEventGroupRequest(event_group_id=tutorial.ALADDIN_EVENT_GROUP))
    assert env.response_code == pb.OK
    assert tutorial.ALADDIN_EVENT_STEP in cm_updates(env)[1]


async def test_grand_1f_is_the_video_battle(client):
    """Grand 1-F (Davy Jones, before the first map chest) as measured on the device (squad
    power 153 with Mickey, Hook, Ariel, Sulley and Magical Meteor): waves of 2 / 2 / 5, Davy Jones at the node's
    level 4 with his passives working (his summon, his chest), all
    enemies at the gamedata enemyStats level."""
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.SULLEY, tutorial.HOOK], open_battles=[(GRAND, 0, 5, 0)])
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]
    start = pb.PveBattleStartRequest(campaign_identifier=ident((GRAND, 0, 5, 0)), units=squad, leader_unit=squad[0])
    bs = pb.BattleLib_Bootstrap.FromString(
        (await client.call("pve_battle_start", start, pb.PveBattleStartResponse)).bootstrap_bytes)
    waves = [list(sq.units) for p in bs.players if not p.is_human for sq in p.squads]
    assert [len(w) for w in waves] == [2, 2, 5]
    assert all(u.level == 4 for w in waves for u in w)
    davy = next(u for u in waves[2] if u.name_key == "DAVY_JONES_UNIT_NAME")
    names = {a.name_key for a in davy.abilities}
    assert {"DAVY_JONES_ABILPASSIVEA_NAME", "DAVY_JONES_ABILPASSIVEB_NAME"} <= names


async def test_map_chest_and_magical_beginnings_finish_the_training(client):
    gd = game(client).gamedata
    pid = client.public_id
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = player(client)
    for uid in (tutorial.SULLEY, tutorial.HOOK):
        p.unit_inventory.append(g.new_unit(gd, gd.by_id("unit")[uid]))
    game(client).save(pid)
    await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd))
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]
    # the chest can't be claimed before the map is done
    for node in range(5):
        await battle(client, (GRAND, 0, node, 0), squad)
    r = await client.call_raw("claim_activity", pb.ClaimActivityRequest(definition_id=GRAND_MAP1_CHEST))
    assert r.response_code == pb.BAD_REQUEST
    await battle(client, (GRAND, 0, 5, 0), squad)
    chest = activity(player(client), GRAND_MAP1_CHEST)
    assert chest.current_value == chest.required_value == 6
    gold = item_count(player(client), 13)
    # reward_choice is 1-based (the client sends the selected index + 1)
    claim = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=GRAND_MAP1_CHEST, reward_choice=1),
                              pb.ClaimActivityResponse)
    assert {i.id: i.count for i in claim.inventory_delta.items}[13] == 15_000
    assert item_count(player(client), 13) == gold + 15_000
    assert activity(player(client), GRAND_MAP1_CHEST) is None
    # TUTORIAL_QUEST_COMPLETE is done after 6 Grand battles; claiming it ends the training
    assert activity(player(client), tutorial.TUTORIAL_ACTIVITY_ID).current_value == 6
    assert tutorial.in_tutorial(game(client), pid)
    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=tutorial.TUTORIAL_ACTIVITY_ID),
                      pb.ClaimActivityResponse)
    env = client.last_envelope
    assert not tutorial.in_tutorial(game(client), pid)
    p = player(client)
    assert [a for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY]  # daily quests start
    assert item_count(p, tutorial.MAGICAL_BEGINNINGS_PIN) == 1
    pushed = [pb.LockableFeatureUpdated.FromString(m.payload) for m in env.dynamic_messages
              if m.type == pb.LOCKABLE_FEATURE_UPDATED_DYNAMIC_MESSAGE]
    assert g.lockable_feature_ids()["PVE_RETREAT"] in {f.feature_index for u in pushed for f in u.updated_features}


async def test_aladdin_unlock_asks_for_a_name(client):
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = player(client)
    p.item_inventory.add(id=int(gd.by_id("unit")[tutorial.ALADDIN]["promotionMaterial"]), count=10)
    game(client).save(client.public_id)
    r = await client.call_raw("promote_unit", pb.PromoteUnitRequest(unit_id=tutorial.ALADDIN))
    assert r.response_code == pb.OK
    msgs = [m for m in r.dynamic_messages if m.type == pb.AGE_GATE_STATUS_DYNAMIC_MESSAGE]
    assert pb.AgeGateStatusMessage.FromString(msgs[0].payload).status == pb.NEEDS_TO_SEE_AGE_GATE
    await client.call("age_gate", pb.AgeGateRequest(age=100), pb.AgeGateResponse)
    assert player(client).age_gate_status == pb.PASSED_AGE_GATE
    # the client only learns the new status from the dynamic message (else it shows the name prompt again)
    msgs = [m for m in client.last_envelope.dynamic_messages if m.type == pb.AGE_GATE_STATUS_DYNAMIC_MESSAGE]
    assert pb.AgeGateStatusMessage.FromString(msgs[0].payload).status == pb.PASSED_AGE_GATE
    r = await client.call_raw("player", pb.PlayerRequest())
    assert not [m for m in r.dynamic_messages if m.type == pb.AGE_GATE_STATUS_DYNAMIC_MESSAGE]  # asked once


async def test_reset_groups_are_not_completed_by_the_client(client):
    """A resetsUntilAutoCompleted group stays until its auto-complete requirement holds."""
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    st = tutorial.state(game(client), client.public_id)
    assert TAKE_SULLEY not in st.completed


# --- guide steps that must always be able to finish ---------------------------------------------------------------

TRIGGER_STEP = 383356483470825  # CM_TUTORIAL_VILLAINS_HAS_TRIGGER (Heroes Campaign)
VILLAIN_TEAM_STEP = 3009441011654938  # CM_TUTORIAL_VILLAINS_HAS_YZMA (after Heroes 1-C with Yzma)
DAVY_JONES_STEP = 6475207047131213  # CM_TUTORIAL_BATTLE_1F_HOOK (Grand 1-F)
HEROES = tutorial.HEROES


def give(client, *, units=(), spells=(), open_battles=()) -> None:
    gd, p = game(client).gamedata, player(client)
    for uid in units:
        p.unit_inventory.append(g.new_unit(gd, gd.by_id("unit")[uid]))
    for sid in spells:
        p.spell_inventory.add(definition_id=sid, level=1, power_rating=g.spell_power_rating(gd, 1))
    for t in open_battles:
        from arcane_server.handlers.campaign import get_progress

        get_progress(p, t)
    game(client).save(client.public_id)


@pytest.mark.parametrize("win", [True, False])
async def test_trigger_step_finishes_after_heroes_1c_whatever_the_spells(client, win):
    """Friend's report: "the tutorial wants you to add Trigger as a spell. I already had 2 spells set ... the tutorial
    cues would not let me get to the spell selection". The step only points at the squad screen's BATTLE button and
    restarts until HasPlayed1C: that is Heroes 1-C (its deep link is CAMPAIGN:16:next), which the server read as
    Villains 1-C, so the step never ended and kept every screen locked. Played = won or lost."""
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.SULLEY, tutorial.HOOK], spells=[tutorial.MAGIC_METEOR, 4635352387481613, tutorial.TRIGGER],
         open_battles=[(HEROES, 0, 2, 0)])
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert TRIGGER_STEP in player(client).unlocked_contextual_message_group_ids
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY]  # the Heroes Campaign fields heroes only
    await client.call("pve_battle_start", pb.PveBattleStartRequest(
        campaign_identifier=ident((HEROES, 0, 2, 0)), units=squad, leader_unit=squad[0],
        spells=[tutorial.MAGIC_METEOR, 4635352387481613]), pb.PveBattleStartResponse)  # two other spells: no Trigger
    await client.call("pve_battle_end", pb.PveBattleEndRequest(win=win, star_level=3 if win else 0),
                      pb.PveBattleEndResponse)
    assert TRIGGER_STEP in cm_updates(client.last_envelope)[1]
    assert TRIGGER_STEP not in player(client).unlocked_contextual_message_group_ids
    assert TRIGGER_STEP in tutorial.state(game(client), client.public_id).completed


async def test_villain_team_step_ends_on_heroes_1d(client):
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.YZMA, tutorial.SULLEY], open_battles=[(HEROES, 0, 2, 0), (HEROES, 0, 3, 0)])
    heroes = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY]  # Yzma (a villain) can't fight in the Heroes Campaign
    await battle(client, (HEROES, 0, 2, 0), heroes)
    assert VILLAIN_TEAM_STEP in player(client).unlocked_contextual_message_group_ids
    await battle(client, (HEROES, 0, 3, 0), heroes)
    assert VILLAIN_TEAM_STEP in cm_updates(client.last_envelope)[1]


async def test_a_lost_tutorial_battle_lets_the_player_go_train(server, client):
    """Friend's report: "the Davy Jones level before the first treasure chest ... after 1 failure there was no way to
    navigate away from the tutorial path to upgrade characters or try another level". The Davy Jones step points
    from the home screen into 1-F and restarts until 1-F is won; the defeat screen has no shortcuts and retreat is
    locked until the onboarding is done. After a defeat the step is withdrawn until the next login."""
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    give(client, units=[tutorial.SULLEY, tutorial.HOOK], open_battles=[(GRAND, 0, 5, 0)])
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert DAVY_JONES_STEP in player(client).unlocked_contextual_message_group_ids
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]
    await battle(client, (GRAND, 0, 5, 0), squad, win=False)
    assert DAVY_JONES_STEP in cm_updates(client.last_envelope)[1]  # the client drops it
    for rpc, req, res in (("player", pb.PlayerRequest(), pb.PlayerResponse),
                          ("train_unit", pb.TrainUnitRequest(unit_id=tutorial.MICKEY), None)):
        env = await client.call_raw(rpc, req)
        assert DAVY_JONES_STEP not in cm_updates(env)[0]
    st = tutorial.state(game(client), client.public_id)
    assert DAVY_JONES_STEP not in st.completed and DAVY_JONES_STEP not in player(client).unlocked_contextual_message_group_ids
    # the next login guides to the battle again; winning it ends the step
    again = await GameClient(server, client.anon_id).login()
    await again.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    assert DAVY_JONES_STEP in player(client).unlocked_contextual_message_group_ids
    await battle(again, (GRAND, 0, 5, 0), squad)
    assert DAVY_JONES_STEP in cm_updates(again.last_envelope)[1]
    await again.ws.close()


@pytest.mark.requires_client_data
def test_every_restarting_guide_step_names_a_battle_its_own_deep_link_leads_to():
    """The class of the Trigger soft-lock: a resetsUntilAutoCompleted step blocks the screens it points at until its
    auto-complete requirement holds, so the requirement must be one the server evaluates, and a battle it names must
    be in the campaign the step's deep links send the player to."""
    gd = Gamedata(load_settings().gamedata_json)
    checked = 0
    for grp in tutorial.groups(gd):
        if not grp.get("resetsUntilAutoCompleted") or grp.get("unlockRequirement") == "NeverUnlock":
            continue
        auto = grp.get("autoCompleteRequirement") or ""
        assert tutorial.implemented(auto), (grp["id"], auto)
        key = tutorial.requirement_battle(auto)
        links = {int(m["deepLinkSublocation"].split(":")[0]) for m in grp.get("messages", [])
                 if m.get("deepLinkLocation") == "CAMPAIGN" and (m.get("deepLinkSublocation") or "")[:1].isdigit()}
        if key is not None and key[0] == "campaign" and links:
            assert links == {key[1]}, (grp["id"], auto, links)
            checked += 1
    assert checked >= 5  # 1-C Meteor, 1-D, 1-F, Heroes 1-C Trigger, Heroes 1-D...


# --- skip -------------------------------------------------------------------------------------------------------


async def test_skip_tutorial(client):
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd), win=False)
    await client.call("skip_tutorial", pb.SkipTutorialRequest(), pb.SkipTutorialResponse)
    p = player(client)
    owned = {u.definition_id for u in p.unit_inventory}
    assert {tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK, tutorial.ALADDIN} <= owned
    assert tutorial.MAGIC_METEOR in {s.definition_id for s in p.spell_inventory}
    s = stars(p)
    assert s[TUTORIAL_BATTLE] == 3 and all(s[(GRAND, 0, n, 0)] == 3 for n in range(6))
    mickey = next(u for u in p.unit_inventory if u.definition_id == tutorial.MICKEY)
    assert mickey.level == 2 and mickey.gear_slot_equipped[3]
    ariel = next(u for u in p.unit_inventory if u.definition_id == tutorial.ARIEL)
    assert ariel.gear_tier == 2
    assert activity(p, GRAND_MAP1_CHEST) is None and activity(p, tutorial.TUTORIAL_ACTIVITY_ID) is None
    assert not tutorial.in_tutorial(game(client), client.public_id)
    assert set(p.unlocked_contextual_message_group_ids) >= set(tutorial.skip_info(gd)["messagesToShow"])
    assert [a for a in p.activities if a.type == pb.DAILY_PLAYER_ACTIVITY]
    assert g.lockable_feature_ids()["PVE_RETREAT"] in p.unlocked_features


async def _play_the_tutorial(client) -> pb.Player:
    """The normal run, every step that pays player XP: the tutorial battle, Grand 1-A..1-F, the map chest, the
    onboarding event's battle, the tutorial quest (the shop's Sulley and 1-E's Hook given directly)."""
    gd = game(client).gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd))
    give(client, units=[tutorial.SULLEY, tutorial.HOOK])
    squad = [tutorial.MICKEY, tutorial.ARIEL, tutorial.SULLEY, tutorial.HOOK]
    for node in range(6):
        await battle(client, (GRAND, 0, node, 0), squad)
        if node == 0:  # the player level step (CmCompletedPlayerLevelBasics) follows Grand 1-A
            assert (player(client).level, item_count(player(client), hc.XP_ITEM)) == (2, 0)
    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=GRAND_MAP1_CHEST, reward_choice=1),
                      pb.ClaimActivityResponse)
    assert player(client).level == 3  # events open at 3 (SCHEDULED_EVENTS): the onboarding event
    await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    await client.call("event_battle_start", pb.EventBattleStartRequest(
        event_id=pb.EventIdentifier(event_content_id=tutorial.ALADDIN_EVENT, tier_index=0), units=squad,
        leader_unit=squad[0]), pb.EventBattleStartResponse)
    await client.call("event_battle_end", pb.EventBattleEndRequest(win=True, star_level=3), pb.EventBattleEndResponse)
    await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=tutorial.TUTORIAL_ACTIVITY_ID),
                      pb.ClaimActivityResponse)
    assert not tutorial.in_tutorial(game(client), client.public_id)
    return player(client)


async def test_skip_tutorial_reaches_the_player_level_of_the_tutorial(server, client):
    """Phone report: after skipping the tutorial the player level did not go up. The skip completes the player level
    step (after Grand 1-A) and the onboarding event (events open at level 3), and its completion text says every
    tutorial reward was given, so it leaves the player where the tutorial does: its battles' and the tutorial quest's
    XP, level 4 with 10 XP, each level-up's energy, the level's features."""
    played = await _play_the_tutorial(client)
    assert (played.level, item_count(played, hc.XP_ITEM)) == (4, 10)

    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    gd = server.app[GAME].gamedata
    await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await battle(c, TUTORIAL_BATTLE, tutorial.tutorial_units(gd), win=False)
    before = server.app[GAME].player(c.public_id)
    energy_before = {k: item_count(before, i) for k, i in energy.energy_ids(gd).items()}
    await c.call("skip_tutorial", pb.SkipTutorialRequest(), pb.SkipTutorialResponse)
    skipped = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert (skipped.level, item_count(skipped, hc.XP_ITEM)) == (played.level, item_count(played, hc.XP_ITEM))
    for key, amount in hc.LEVEL_UP_ENERGY.items():  # three level-ups' energy
        item = energy.energy_ids(gd)[key]
        assert item_count(skipped, item) >= energy_before[key] + 3 * amount
    ids = g.lockable_feature_ids()
    assert {ids["SCHEDULED_EVENTS"], ids["AUTO_BATTLE"], ids["INBOX"]} <= set(skipped.unlocked_features)
    await c.ws.close()


async def test_an_account_that_skipped_before_the_fix_gets_the_xp_once(server, client):
    """Accounts that skipped while the skip paid no level (level 1, the tutorial quest's 10 XP lying unspent) are
    brought to the tutorial's XP once, when next loaded; one that played the tutorial is left as it is."""
    gd, game_ = server.app[GAME].gamedata, server.app[GAME]
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    await battle(client, TUTORIAL_BATTLE, tutorial.tutorial_units(gd), win=False)
    await client.call("skip_tutorial", pb.SkipTutorialRequest(), pb.SkipTutorialResponse)
    pid = client.public_id
    p = player(client)
    p.level = 1  # as the old skip left it
    next(it for it in p.item_inventory if it.id == hc.XP_ITEM).count = 10
    st = tutorial.state(game_, pid)
    st.skip_xp = False
    tutorial.save_state(game_, pid, st)
    game_.save(pid)
    game_._players.pop(pid)  # as after a restart
    tutorial._CACHE.pop(game_, None)

    p = game_.player(pid)
    assert (p.level, item_count(p, hc.XP_ITEM)) == (4, 10)
    assert game_.db.load_player(pid).level == 4  # saved
    p.level = 1  # not repaired twice
    assert game_.player(pid).level == 1

    played = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    done = await _play_the_tutorial(played)
    st = tutorial.state(game_, played.public_id)
    st.skip_xp = False
    tutorial.save_state(game_, played.public_id, st)
    xp = item_count(done, hc.XP_ITEM)
    assert (game_.player(played.public_id).level, item_count(game_.player(played.public_id), hc.XP_ITEM)) == (4, xp)
    assert tutorial.state(game_, played.public_id).skip_xp
    await played.ws.close()


async def test_skip_tutorial_toggle_starts_new_accounts_past_it(server, settings):
    game_ = server.app[GAME]
    object.__setattr__(game_, "settings", dataclasses.replace(
        settings, toggles=dataclasses.replace(settings.toggles, skip_tutorial=True)))
    c = await GameClient(server, "test-" + uuid.uuid4().hex).login()
    p = (await c.call("player", pb.PlayerRequest(), pb.PlayerResponse)).player
    assert stars(p)[TUTORIAL_BATTLE] == 3 and tutorial.SULLEY in {u.definition_id for u in p.unit_inventory}
    assert not tutorial.in_tutorial(game_, c.public_id)
    await c.ws.close()


# --- accounts from before the tutorial ----------------------------------------------------------------------------


IMPORTED = "0000B003"


async def test_imported_accounts_are_unaffected(server, tmp_path):
    """An account exported from a server without the tutorial (a hand-built level 30 account)."""
    from official_units import official_units

    game_ = server.app[GAME]
    old = pb.Player(id=IMPORTED, username="Player3", level=30, creation_timestamp=1_590_000_000)
    old.unit_inventory.extend(official_units())
    export = tmp_path / "export.json"
    export.write_bytes(accounts.export_json(old, 1_605_000_000))
    players = accounts.read_players(export, None, False)
    accounts.import_players(game_.db, game_.gamedata, players, replace=False)
    before = game_.db.load_player(IMPORTED)
    anon = "test-" + uuid.uuid4().hex
    game_.db.create_account(anon)
    accounts.bind_device(game_.db, IMPORTED, anon)
    c = await GameClient(server, anon).login()
    assert c.public_id == IMPORTED
    r = await c.call_raw("player", pb.PlayerRequest())
    p = pb.PlayerResponse.FromString(r.payload).player
    assert tutorial.state(game_, IMPORTED) is None and not tutorial.in_tutorial(game_, IMPORTED)
    assert list(p.unlocked_contextual_message_group_ids) == list(before.unlocked_contextual_message_group_ids)
    assert not [m for m in r.dynamic_messages if m.type == pb.CONTEXTUAL_MESSAGE_UNLOCK_DYNAMIC_MESSAGE]
    from arcane_server import lifetime_quests

    lifetime = (pb.LIFETIME_PLAYER_ACTIVITY, pb.LIFETIME_CHOOSE_REWARD_PLAYER_ACTIVITY, pb.TUTORIAL_PLAYER_ACTIVITY)
    chests = set(map_chests.definitions())  # every map chest is served until claimed (test_map_chests.py)
    served_lifetime = {s.activity.definition_id for s in lifetime_quests.all_stages()}
    assert {a.definition_id for a in p.activities if a.type in lifetime} - chests - served_lifetime == {
        a.definition_id for a in before.activities if a.type in lifetime} - chests - served_lifetime
    assert g.lockable_feature_ids()["PVE_RETREAT"] in p.unlocked_features
    await c.call("dismiss_contextual_message", pb.DismissContextualMessageRequest(message_group_id=HOME_HINT),
                 pb.DismissContextualMessageResponse)
    assert tutorial.state(game_, IMPORTED) is None
    await c.ws.close()
