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
