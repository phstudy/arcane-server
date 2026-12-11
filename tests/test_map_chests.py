"""Campaign map reward chests (map_chests.py): every chest the client's maps name is defined, shown locked until its
map is done, then claimable, and never shown as opened before it was earned."""

from __future__ import annotations

import dataclasses

import pytest

from arcane_server import flatbuf, map_chests
from arcane_server.app import GAME
from arcane_server.config import load_settings
from arcane_server.proto import serverproto_pb2 as pb

GRAND = 7495537894870835
GRAND_MAP2_CHEST = 39626535454165  # never defined before every chest was (shown as opened)
WRECK_IT_RALPH_CHEST = 1921719985338982  # gamedata rewardAsset: the 2D store option
VILLAINS_ELITE_MAP1_CHEST = 99165263685740  # the same
GRAND_MAP3_CHEST = 87373507830869  # defined since the first chests (could have been claimed)


@pytest.fixture
def settings(settings, tmp_path):
    return dataclasses.replace(settings, db_path=tmp_path / "test.sqlite3", seed_player=None,
                               toggles=dataclasses.replace(settings.toggles, skip_tutorial=False))


def game(client):
    return client.http.app[GAME]


def activity(p: pb.Player, aid: int) -> pb.PlayerActivity | None:
    return next((a for a in p.activities if a.definition_id == aid), None)


def win_map(p: pb.Player, gd, campaign: int, map_index: int) -> None:
    for k in map_chests.map_battles(gd, campaign, map_index):
        p.campaign_progress.add(campaign_identifier=pb.CampaignIdentifier(
            campaign_id=k[0], map_index=k[1], node_index=k[2], battle_index=k[3]), star_level=3)


def test_every_chest_the_client_expects_is_defined(client):
    gd = game(client).gamedata
    assert map_chests.problems(gd) == []
    expected = map_chests.expected(gd)
    assert len(expected) == 40  # the unique non-zero rewardPlayerActivityId of every map with nodes
    assert set(expected) <= set(map_chests.definitions())


def test_a_missing_definition_says_how_to_add_it(client, monkeypatch):
    gd = game(client).gamedata
    defs = dict(map_chests.definitions())
    del defs[GRAND_MAP2_CHEST]
    monkeypatch.setattr(map_chests, "definitions", lambda: defs)
    (problem,) = map_chests.problems(gd)
    assert str(GRAND_MAP2_CHEST) in problem and "content/campaigns/map_chests.json" in problem
    assert "campaign 7495537894870835" in problem and "map 1" in problem and "DIFFERENCES.md" in problem


def test_chest_shows_the_maps_3d_reward(client):
    """The map tile shows the first choice's preview asset in its 3D reward view instead of the default chest: a map's
    own 3D reward prefab (gamedata rewardAsset, cmp_shared/campaign_reward_*) is kept; a 2D store option (Wreck-It
    Ralph, Lion King, Villains Elite) drew only the rock, where gameplay videos show the purple chest."""
    gd = game(client).gamedata
    a = map_chests.activity(gd, GRAND_MAP2_CHEST)
    assert [c.preview_asset for c in a.reward_choices] == ["cmp_shared/campaign_reward_hero"]
    assert map_chests.activity(gd, GRAND_MAP3_CHEST).reward_choices[0].preview_asset == "cmp_shared/campaign_reward_global"
    for store_map_chest in (WRECK_IT_RALPH_CHEST, VILLAINS_ELITE_MAP1_CHEST):
        choices = map_chests.activity(gd, store_map_chest).reward_choices
        assert [c.preview_asset for c in choices] == ["cmp_shared/campaign_reward_global"] * len(choices)
    for aid in map_chests.expected(gd):
        assert {c.preview_asset for c in map_chests.activity(gd, aid).reward_choices} <= map_chests.TILE_CHESTS, aid


def test_served_maps_name_their_tile_chest(client):
    """A claimed chest has no activity: the tile draws the map's rewardAsset from the gamedata the client downloaded,
    so the served gamedata names the same 3D chest the choices preview (all three states look alike)."""
    from arcane_server import served_gamedata

    g = game(client)
    served = served_gamedata.served_gamedata(g, "http://test").data
    seen = {}
    for t in flatbuf.tables_of(served, "StaticGamedata", frozenset({"CampaignMap"}))["CampaignMap"]:
        pos = flatbuf.field(served, t, flatbuf.field_index("CampaignMap", "rewardAsset"))
        if pos is not None:
            seen[t] = flatbuf.read_string(served, pos)
    assert seen and set(seen.values()) <= map_chests.TILE_CHESTS
    original = {m.get("rewardAsset") for c in g.gamedata.table("campaign") for m in c.get("maps") or []}
    assert any(a and a not in map_chests.TILE_CHESTS for a in original)  # the 2D store options it replaced
    for c in g.gamedata.table("campaign"):
        for mi, m in enumerate(c.get("maps") or []):
            if m.get("rewardPlayerActivityId") and m.get("nodes"):
                assert map_chests.tile_chest(m.get("rewardAsset")) == map_chests.preview(g.gamedata, int(c["id"]), mi)


def test_tile_chest_bundle_must_ship(client):
    g = game(client)
    assert map_chests.asset_problems(g.content.bundle_sizes) == []
    (problem,) = map_chests.asset_problems({})
    assert "cmp_shared" in problem and "TILE_CHESTS" in problem


@pytest.mark.parametrize("asset", sorted(map_chests.TILE_CHESTS))
def test_tile_chest_is_a_3d_model(asset):
    """Each TILE_CHESTS prefab is a 3D model (Transform root with a mesh under it) the reward camera can draw; the 2D
    store option (RectTransform root, a RawImage) is not, so it can never be listed by mistake."""
    unitypy = pytest.importorskip("UnityPy")
    path = load_settings().assets_dir / asset.split("/", 1)[0]
    if not path.exists():
        pytest.skip("content set not present")
    assert _is_3d(unitypy.load(str(path)), asset.split("/", 1)[1])
    store = load_settings().assets_dir / "store_player_activity_reward_global"
    assert not _is_3d(unitypy.load(str(store)), "player_activity_reward_global")


def _is_3d(env, name: str) -> bool:
    root = next(o.read() for path, o in env.container.items() if path.rsplit("/", 1)[-1] == f"{name}.prefab")

    def parts(go):
        comps = [c.deref() if hasattr(c, "deref") else c for c in
                 ((c.component if hasattr(c, "component") else c) for c in go.m_Component)]
        return {c.type.name: c for c in comps}

    def has_mesh(tr) -> bool:
        go = tr.m_GameObject.read()
        return "MeshRenderer" in parts(go) or any(has_mesh(ch.read()) for ch in tr.m_Children)

    p = parts(root)
    return "Transform" in p and "RectTransform" not in p and has_mesh(p["Transform"].read())


async def test_new_account_has_every_chest_locked(client):
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = game(client).player(client.public_id)
    for aid in map_chests.expected(game(client).gamedata):
        a = activity(p, aid)
        assert a is not None, aid
        assert a.current_value < a.required_value, aid


async def test_existing_account_is_repaired_once(client):
    """An account from before every chest was defined: an undefined chest was simply absent (the client draws an absent
    chest as opened). Absent chests of unfinished maps come back locked; a never-defined chest of a finished map comes
    back claimable; a chest that was defined and is gone from a finished map was claimed and stays so."""
    g = game(client)
    gd = g.gamedata
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = g.player(client.public_id)
    del p.activities[:]
    win_map(p, gd, GRAND, 1)
    win_map(p, gd, GRAND, 2)
    g.save(client.public_id)
    map_chests.forget_repair(g, client.public_id)
    g._players.pop(client.public_id)

    p = g.player(client.public_id)
    chest2 = activity(p, GRAND_MAP2_CHEST)
    assert chest2 is not None and chest2.current_value == chest2.required_value  # claimable
    assert activity(p, GRAND_MAP3_CHEST) is None  # claimed before
    chest5 = activity(p, map_chests.chest_of(gd, GRAND, 4))
    assert chest5 is not None and chest5.current_value < chest5.required_value  # locked

    r = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=GRAND_MAP2_CHEST, reward_choice=1),
                          pb.ClaimActivityResponse)
    assert r.inventory_delta.items
    g._players.pop(client.public_id)
    assert activity(g.player(client.public_id), GRAND_MAP2_CHEST) is None  # once: a claimed chest stays claimed


async def test_stored_chests_take_the_current_definition(client):
    """Chests stored with an older definition (e.g. the 2D store preview) are served as defined now, progress kept."""
    g = game(client)
    await client.call("player", pb.PlayerRequest(), pb.PlayerResponse)
    p = g.player(client.public_id)
    a = activity(p, GRAND_MAP3_CHEST)
    a.reward_choices[0].preview_asset = "store_player_activity_reward_global/player_activity_reward_global"
    a.current_value = 3
    g.save(client.public_id)
    g._players.pop(client.public_id)
    a = activity(g.player(client.public_id), GRAND_MAP3_CHEST)
    assert a.reward_choices[0].preview_asset == "cmp_shared/campaign_reward_global"
    assert a.current_value == 3


# --- what the client shows as the player progresses ---------------------------------------------------------------
# The client decides a map chest from the activity it holds alone: no activity = Claimed; activity with
# current_value < required_value = Locked; otherwise Claimable. It holds the activities of the `player` response and
# replaces one whenever a PLAYER_ACTIVITY dynamic message brings it. The chest must turn claimable right after the
# map's last battle is won, on every kind of account, without logging in again (a player report: the chest after
# Toy Story 1-J and the Heroes Elite chest after 4-G stayed locked on an imported account).


class ClientView:
    """The activities the client holds: the `player` response's, replaced by every PLAYER_ACTIVITY dynamic message."""

    def __init__(self, res: pb.PlayerResponse):
        self.activities = {a.definition_id: a for a in res.player.activities}

    def take(self, envelope: pb.ResponseEnvelope) -> None:
        for m in envelope.dynamic_messages:
            if m.type == pb.PLAYER_ACTIVITY_DYNAMIC_MESSAGE:
                a = pb.PlayerActivity.FromString(m.payload)
                self.activities[a.definition_id] = a

    def chest(self, aid: int) -> str:
        a = self.activities.get(aid)
        if a is None:
            return "claimed"
        return "locked" if a.current_value < a.required_value else "claimable"


ACCOUNT_KINDS = ("skipped-tutorial", "imported", "no-tutorial-state")
IMPORTED = "0A1B2C3D"  # the public id of the imported save (made up)
TOY_STORY = 5532782409176181  # the Toy Story side campaign


async def account(server, kind: str):
    """A logged-in client of this kind: a new account that skipped the tutorial, a save imported and bound to the
    device (no tutorial state: accounts.import_players), an account from before the tutorial existed or made from
    ARCANE_SEED_PLAYER (its tutorial state absent)."""
    import uuid

    from conftest import GameClient

    from arcane_server import accounts, tutorial

    g = server.app[GAME]
    anon = "test-" + uuid.uuid4().hex
    if kind == "imported":  # another device's account, exported and imported here under its own id
        other = await GameClient(server, "test-" + uuid.uuid4().hex).login()
        tutorial.skip_player(g, other.public_id, g.player(other.public_id))
        p = pb.Player()
        p.CopyFrom(g.player(other.public_id))
        await other.ws.close()
        p.id = IMPORTED
        accounts.import_players(g.db, g.gamedata, [p], replace=True, save=g.put_player, load=g.peek_player,
                                club_store=g)
        accounts.bind_device(g.db, p.id, anon)
    c = await GameClient(server, anon).login()
    if kind == "imported":
        assert c.public_id == IMPORTED
    if kind == "skipped-tutorial":  # this file's accounts start in the tutorial (settings above)
        tutorial.skip_player(g, c.public_id, g.player(c.public_id))
        g.save(c.public_id)
    if kind == "no-tutorial-state":
        tutorial._conn(g).execute("DELETE FROM tutorial_state WHERE public_id=?", (c.public_id,))
        tutorial._CACHE.get(g, {}).pop(c.public_id, None)
    assert (tutorial.state(g, c.public_id) is None) == (kind != "skipped-tutorial")
    return c


def set_stars(p: pb.Player, key: tuple[int, int, int, int], stars: int) -> None:
    for cp in p.campaign_progress:
        ci = cp.campaign_identifier
        if (ci.campaign_id, ci.map_index, ci.node_index, ci.battle_index) == key:
            cp.star_level = stars
            return
    p.campaign_progress.add(campaign_identifier=pb.CampaignIdentifier(
        campaign_id=key[0], map_index=key[1], node_index=key[2], battle_index=key[3]), star_level=stars)


async def win_battle(client, key: tuple[int, int, int, int], end_on=None) -> pb.ResponseEnvelope:
    """Start the battle and report it won (`end_on`: a new connection to report it on, the first one closed)."""
    from conftest import fielded_squad

    from arcane_server import energy
    from arcane_server.handlers.campaign import battle_def
    from arcane_server.inventory import grant_item

    g = game(client)
    p = g.player(client.public_id)
    bdef = battle_def(g.gamedata, key)
    units = fielded_squad(g, p, int(bdef.get("battleRestriction", 0)))
    if (cost_id := int(bdef.get("entryCostId", 0))) and (cost := int(bdef.get("entryCostCount", 0))):
        if energy.is_energy(g.gamedata, cost_id):
            energy.grant(g.gamedata, p, cost_id, cost)
        else:
            grant_item(p, cost_id, cost)
    g.save(client.public_id)
    ci = pb.CampaignIdentifier(campaign_id=key[0], map_index=key[1], node_index=key[2], battle_index=key[3])
    await client.call("pve_battle_start", pb.PveBattleStartRequest(
        campaign_identifier=ci, units=units, spells=[s.definition_id for s in p.spell_inventory[:2]],
        leader_unit=units[0]), pb.PveBattleStartResponse)
    if end_on is not None:
        await client.ws.close()
        client = await end_on()
    res = await client.call_raw("pve_battle_end", pb.PveBattleEndRequest(win=True, star_level=3))
    assert res.response_code == pb.OK, res.error_message
    return res


@pytest.mark.parametrize("kind", ACCOUNT_KINDS)
async def test_winning_a_maps_last_battle_makes_its_chest_claimable(server, kind):
    """Every map chest (all campaigns: Grand, Heroes, Villains, their Elite maps, Ascension, Inferno, the side
    campaigns), on every kind of account: the map won but its last battle, the client shows the chest locked; that
    battle won, the same session's client shows it claimable; claimed, it shows it opened."""
    client = await account(server, kind)
    try:
        g = game(client)
        gd = g.gamedata
        p = g.player(client.public_id)
        chests = map_chests.expected(gd)
        kept = [a for a in p.activities if a.definition_id not in chests]  # (the server puts them back as earned)
        del p.activities[:]
        p.activities.extend(kept)
        for (cid, mi) in chests.values():
            *before, last = map_chests.map_battles(gd, cid, mi)
            for k in before:
                set_stars(p, k, 3)
            set_stars(p, last, 0)
        g.save(client.public_id)
        view = ClientView(await client.call("player", pb.PlayerRequest(), pb.PlayerResponse))
        stuck = []
        for aid, (cid, mi) in map_chests.expected(gd).items():
            assert view.chest(aid) == "locked", (kind, aid)
            view.take(await win_battle(client, map_chests.map_battles(gd, cid, mi)[-1]))
            if view.chest(aid) != "claimable":
                stuck.append((cid, mi, aid))
        assert stuck == [], f"{kind}: chests still locked after their map's last battle: {stuck}"
        aid = next(iter(map_chests.expected(gd)))
        r = await client.call("claim_activity", pb.ClaimActivityRequest(definition_id=aid, reward_choice=1),
                              pb.ClaimActivityResponse)
        assert r.inventory_delta.items
        view = ClientView(await client.call("player", pb.PlayerRequest(), pb.PlayerResponse))
        assert view.chest(aid) == "claimed"
    finally:
        await client.ws.close()


@pytest.mark.parametrize("kind", ACCOUNT_KINDS)
async def test_a_stuck_chest_is_claimable_at_the_next_login(server, kind):
    """An account that won a whole map while its chest's progress was not kept (the report's state: the map done, the
    chest stored below its requirement) gets it claimable in the `player` response of its next login."""
    client = await account(server, kind)
    try:
        g = game(client)
        gd = g.gamedata
        p = g.player(client.public_id)
        for aid, (cid, mi) in map_chests.expected(gd).items():
            if activity(p, aid) is None:
                p.activities.append(map_chests.activity(gd, aid))
            for k in map_chests.map_battles(gd, cid, mi):
                set_stars(p, k, 3)
            a = activity(p, aid)
            a.current_value = a.required_value - 1 if a.required_value > 1 else 0
        g.db.save_player(p)
        g._players.pop(client.public_id)
        view = ClientView(await client.call("player", pb.PlayerRequest(), pb.PlayerResponse))
        assert {aid: view.chest(aid) for aid in map_chests.expected(gd)} == dict.fromkeys(
            map_chests.expected(gd), "claimable")
    finally:
        await client.ws.close()


async def test_a_win_reported_first_after_a_reconnect_reaches_the_client(server):
    """The battle started on one connection, its result the first RPC of the next (pending_battles keeps it): the
    chest still reaches the client as claimable (its view from the earlier `player` response)."""
    from conftest import GameClient

    client = await account(server, "no-tutorial-state")
    g = game(client)
    gd = g.gamedata
    aid = map_chests.chest_of(gd, TOY_STORY, 0)
    *before, last = map_chests.map_battles(gd, TOY_STORY, 0)
    p = g.player(client.public_id)
    for k in before:
        set_stars(p, k, 3)
    set_stars(p, last, 0)
    g.save(client.public_id)
    view = ClientView(await client.call("player", pb.PlayerRequest(), pb.PlayerResponse))
    assert view.chest(aid) == "locked"
    view.take(await win_battle(client, last, end_on=lambda: GameClient(server, client.anon_id).login()))
    assert view.chest(aid) == "claimable"
