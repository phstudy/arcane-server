"""The club dungeon next to club expeditions (Toggles.club_dungeon): its unlock rule (served in the gamedata and
evaluated by the server), the attempts with the VIP perk, the rewards of a battle and of a week, the club quest."""

from __future__ import annotations

import dataclasses
import struct
import time
import uuid

import pytest

from arcane_server import battle_script, clock, flatbuf, served_gamedata
from arcane_server.app import GAME
from arcane_server.config import load_toggles
from arcane_server.game import lockable_feature_ids, unlocked_features_for
from arcane_server.handlers import club_dungeon as cd
from arcane_server.handlers import club_quests, clubs
from arcane_server.proto import serverproto_pb2 as pb
from conftest import GameClient

from synthetic_archive import HOME_CLUB, USER_ID, synthetic_archive  # noqa: F401

pytestmark = pytest.mark.usefixtures("synthetic_archive")

CLUB_COINS = 3058145459290044


def _game(server):
    return server.app[GAME]


def _dungeon(game, on: bool) -> None:
    game.settings = dataclasses.replace(game.settings, toggles=dataclasses.replace(game.settings.toggles, club_dungeon=on))


@pytest.fixture
async def member(server):
    """The account USER_ID (a member of the archived home club), in the middle of a dungeon week."""
    game = _game(server)
    _, start, end = cd._week(game, clock.now())
    clock.install(clock.GameClock(int(time.time()), (start + end) // 2, 1))
    anon = "test-" + uuid.uuid4().hex
    game.db.create_account(anon, public_id=USER_ID)
    c = GameClient(server, anon)
    await c.login()
    game.player(USER_ID).level = 10  # the club dungeon's level
    game.save(USER_ID)
    yield c
    await c.ws.close()


def test_the_toggle_is_on_in_both_profiles():
    assert load_toggles("single", {}).club_dungeon and load_toggles("multiplayer", {}).club_dungeon
    assert not load_toggles("single", {"ARCANE_CLUB_DUNGEON": "0"}).club_dungeon


def test_the_server_evaluates_the_legacy_rule(server):
    game = _game(server)
    fid = lockable_feature_ids()["CLUB_DUNGEON"]
    p = pb.Player(level=10)
    assert fid in unlocked_features_for(game.gamedata, p)
    assert fid not in unlocked_features_for(game.gamedata, pb.Player(level=9))
    _dungeon(game, False)
    assert fid not in unlocked_features_for(game.gamedata, p)


def _served_entry(data: bytes, feature: str) -> dict[str, str]:
    """The served gamedata's lockable feature entry in force for `feature`."""
    buf = bytes(data)
    root = flatbuf.root(buf)
    constants = flatbuf.vector_tables(buf, flatbuf.field(buf, root, flatbuf.field_index("StaticGamedata", "constants")))[0]
    ref = struct.unpack_from("<Q", buf, flatbuf.field(buf, constants, flatbuf.field_index("Constants", "lockableFeaturesRef")))[0]
    fid = lockable_feature_ids()[feature]
    for t in flatbuf.vector_tables(buf, flatbuf.field(buf, root, flatbuf.field_index("StaticGamedata", "lockableFeatures"))):
        if struct.unpack_from("<Q", buf, flatbuf.field(buf, t, flatbuf.field_index("LockableFeatures", "id")))[0] != ref:
            continue
        for e in flatbuf.vector_tables(buf, flatbuf.field(buf, t, flatbuf.field_index("LockableFeatures", "lockableFeaturesList"))):
            if struct.unpack_from("<b", buf, flatbuf.field(buf, e, 0))[0] != fid:
                continue
            out = {}
            for name in ("unlockRequirement", "nameKey", "lockedDescriptionKey"):
                pos = flatbuf.field(buf, e, flatbuf.field_index("LockableFeatureEntry", name))
                out[name] = flatbuf.read_string(buf, pos) if pos is not None else ""
            return out
    raise AssertionError(f"{feature} not in the table in force")


def test_the_served_gamedata_carries_the_legacy_rule(server):
    """The clients (the original app too, through the gamedata delta) see the club dungeon open at level 10 with its
    name for the level-up popup; turned off, the release's NeverUnlock entry as it is."""
    game = _game(server)
    on = served_gamedata.served_gamedata(game, "http://test")
    entry = _served_entry(on.data, "CLUB_DUNGEON")
    assert entry["unlockRequirement"] == "PlayerLevelGreaterThanOrEqualTo10"
    assert entry["nameKey"] == "LOCKABLE_FEATURE_NAME_CLUBDUNGEON"
    assert _served_entry(on.data, "EXPEDITIONS")["unlockRequirement"] == "PlayerLevelGreaterThanOrEqualTo10"
    original = served_gamedata.passport.catalog(game).gamedata
    # the delta carries no script (the app writes its fixed script into the slot: battle_script)
    assert served_gamedata.apply_delta(original, served_gamedata.delta_for(game, on)) == \
        battle_script.without_fixed_script(on.data, original)
    _dungeon(game, False)
    off = served_gamedata.served_gamedata(game, "http://test")
    assert off.version != on.version and _served_entry(off.data, "CLUB_DUNGEON")["unlockRequirement"] == "NeverUnlock"


async def test_locked_dungeon_refuses_its_rpcs_and_home_tiles(member, server):
    game = _game(server)
    _dungeon(game, False)
    env = await member.call_raw("club_dungeon_status", pb.ClubDungeonStatusRequest())
    assert env.response_code == pb.INSUFFICIENT_PLAYER_LEVEL
    home = await member.call("home", pb.HomeRequest(home_club_dungeon_status=pb.HomeClubDungeonStatusRequest()), pb.HomeResponse)
    assert not home.HasField("home_club_dungeon_status")


async def test_vip_gets_the_cavern_crawl_attempt_and_everyone_the_bonus(member, server):
    """3 attempts a day, the VIP perk's one more, and one bonus attempt (the video button) once a day."""
    game = _game(server)
    p = game.player(USER_ID)
    st = (await member.call("club_dungeon_status", pb.ClubDungeonStatusRequest(), pb.ClubDungeonStatusResponse)).status
    assert st.limited_attempts_remaining == 3
    p.vip_expire_timestamp = clubs.now_s() + 86400
    st = (await member.call("club_dungeon_status", pb.ClubDungeonStatusRequest(), pb.ClubDungeonStatusResponse)).status
    assert st.limited_attempts_remaining == 4
    a = await member.call("club_dungeon_attempts", pb.ClubDungeonAttemptsRequest(), pb.ClubDungeonAttemptsResponse)
    assert (a.attempts_used, a.max_attempts) == (0, 4)
    bonus = await member.call("bonus_club_dungeon_attempt", pb.ClaimBonusClubDungeonAttemptRequest(),
                              pb.ClaimBonusClubDungeonAttemptResponse)
    assert bonus.limited_attempts_remaining == 5


async def _squad(game) -> tuple[list[int], list[int]]:
    p = game.player(USER_ID)
    units = sorted(p.unit_inventory, key=lambda u: -u.power_rating)[:5]
    return [u.definition_id for u in units], [s.definition_id for s in p.spell_inventory[:2]]


async def _battle(member, game, win: bool) -> pb.ClubDungeonBattleEndResponse:
    units, spells = await _squad(game)
    await member.call("club_dungeon_battle_start", pb.ClubDungeonBattleStartRequest(units=units, spells=spells),
                      pb.ClubDungeonBattleStartResponse)
    return await member.call("club_dungeon_battle_end", pb.ClubDungeonBattleEndRequest(win=win), pb.ClubDungeonBattleEndResponse)


async def test_a_battle_pays_its_node_rewards_and_counts_for_the_club_quest(member, server):
    """A won battle pays the node's own rewards, a lost one its FOR_LOSS rewards (the content's node 0: 150 / 75 club
    coins); the reward groups are the week's, not a battle's. Its enemies count for the club's defeat quest."""
    game = _game(server)
    before = club_quests.activities(game, HOME_CLUB, clubs.now_s())
    won = await _battle(member, game, True)
    assert [(i.id, i.count) for i in won.inventory_delta.items] == [(CLUB_COINS, 150)]
    sel = await member.call("select_club_dungeon_door", pb.SelectClubDungeonDoorRequest(selected_door=cd._correct_door(
        HOME_CLUB, cd._week(game, clubs.now_s())[0], 0)), pb.SelectClubDungeonDoorResponse)
    st = (await member.call("club_dungeon_status", pb.ClubDungeonStatusRequest(), pb.ClubDungeonStatusResponse)).status
    assert sel.correct_door and (st.current_map, st.current_node) == (0, 1), (sel, st.current_node)
    lost = await _battle(member, game, False)
    assert [(i.id, i.count) for i in lost.inventory_delta.items] == [(CLUB_COINS, 100)]  # node 1's loss reward
    after = club_quests.activities(game, HOME_CLUB, clubs.now_s())

    def defeated(res):
        quest = next(a for a in res.activities if a.sort_order == 3)  # club_quests.QUESTS: "defeat"
        return sum(p.current_value for p in quest.players if p.public_id == USER_ID)

    assert defeated(after) - defeated(before) >= len(cd._nodes()[0][2].battle_data.possible_enemies)


async def test_the_week_pays_the_reward_group_of_the_clubs_furthest_node_by_mail(member, server):
    """At the end of a dungeon week a member who fought in it gets the reward group of the furthest node the club
    reached (the group the rewards panel marks), by inbox (CLUB_DUNGEON_REWARDS_MSG_*), once."""
    game = _game(server)
    await _battle(member, game, False)
    furthest = cd.club_furthest_node(game, HOME_CLUB, cd._week(game, clubs.now_s())[0])
    group = cd.reward_group(furthest)
    _, _, end = cd._week(game, clubs.now_s())
    clock.install(clock.GameClock(int(time.time()), end + 3600, 1))
    await member.call("club_dungeon_status", pb.ClubDungeonStatusRequest(), pb.ClubDungeonStatusResponse)
    await member.call("club_dungeon_status", pb.ClubDungeonStatusRequest(), pb.ClubDungeonStatusResponse)
    inbox = await member.call("get_inbox_messages", pb.InboxMessagesRequest(), pb.InboxMessagesResponse)
    mails = [m for m in inbox.messages if m.subject_key == "CLUB_DUNGEON_REWARDS_MSG_SUBJECT"]
    assert len(mails) == 1
    assert sorted((a.id, a.count) for a in mails[0].attachments) == sorted(group)
