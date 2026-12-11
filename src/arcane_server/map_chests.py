"""Campaign map reward chests.

Each campaign map names its reward chest in gamedata (`maps[].rewardPlayerActivityId`, 0 = no chest): a player
activity of type LIFETIME_CHOOSE_REWARD the server defines (content/campaigns/map_chests.json: rewards and the
battles it needs). The client draws the chest from the player's activity alone: no activity = claimed (opened),
current < required = locked, otherwise claimable. So every chest the maps name must be defined (`problems`, a startup
content check) and present on every player until it is claimed:

- `sync` (every Game.player, so after every change to the player's campaign progress): a chest absent from a map the
  player has not finished is put back locked (it cannot have been claimed: claiming needs the whole map); stored
  chests take their current definition and their progress = battles won on the map, full only when every battle is
  won (never lowered). Before 0.15.1 it ran only after the RPCs of accounts with a tutorial state, so the chests of
  imported / seeded accounts stayed locked on finished maps; sync heals them on the next load.
- `values` (tutorial.after_rpc): what the client was last told of each chest; a chest whose progress changed since
  goes to it as a PLAYER_ACTIVITY dynamic message (the client draws only the activity it holds).
- `repair` (once per account, table map_chest_repair): before every chest was defined an undefined chest was absent
  and drawn as opened; those come back even on finished maps (claimable). A chest that was already defined
  (LEGACY_DEFINED) and is gone from a finished map was claimed and stays claimed.

The chest's look on the map matches the client: it takes the first non-empty choice preview asset, else the map's
rewardAsset, and shows it in the map tile's 3D reward view instead of the default chest, in every state. A claimed
chest has no activity, so it always shows the map's rewardAsset. Only a 3D prefab draws there (`TILE_CHESTS`,
cmp_shared/campaign_reward_*, also the choose-reward popup's option); a 2D store option
(store_player_activity_reward_*) leaves just the rock and "PRIZE". Gameplay videos show the purple chest
(campaign_reward_global) on every map, also on the maps whose rewardAsset is the 2D store option (Wreck-It Ralph,
The Lion King, Villains Elite), and the same 3D chest in the choose-reward popup. So `tile_chest` (the one rule): the
map's rewardAsset when it is a 3D chest, else campaign_reward_global; the choices preview it and served_gamedata
serves it as the map's rewardAsset (`serve_tile_chests`), so all three states draw the same chest. Tests check
against the bundle that every TILE_CHESTS prefab is 3D.
"""

from __future__ import annotations

import sqlite3
from functools import cache
from typing import TYPE_CHECKING, Any

from arcane_server import content_data, flatbuf
from arcane_server.gamedata import Gamedata
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.game import Game

CONTENT = "campaigns/map_chests.json"
# The 3D chest prefabs the map tile's reward view draws (cmp_shared; tests check each is a 3D model in the bundle).
TILE_CHESTS = frozenset({
    "cmp_shared/campaign_reward_global", "cmp_shared/campaign_reward_grand", "cmp_shared/campaign_reward_hero",
    "cmp_shared/campaign_reward_spell", "cmp_shared/campaign_reward_villain",
})
DEFAULT_TILE_CHEST = "cmp_shared/campaign_reward_global"  # the purple chest drawn on every map
# The 21 chests defined before every chest was: one of these gone from a finished map may have been claimed (repair).
LEGACY_DEFINED = frozenset({
    99165263685740, 37649921497708, 13437902134703, 15985464387269, 52133400697914, 14803106270337, 1483717599225706,
    18360528542397, 61965348936191, 87373507830869, 46350630459299, 13792987334969, 80450113554009, 4240733414804770,
    24087921074288, 13891495311939, 46953849987418, 34209678363692, 78456488185667, 17377054802143, 3202674227419320,
})

Battle = tuple[int, int, int, int]


@cache
def definitions() -> dict[int, dict[str, Any]]:
    """activity id -> chest definition (content/campaigns/map_chests.json)."""
    return {int(e["activity"]): e for e in content_data.doc(CONTENT)["chests"]}


def expected(gd: Gamedata) -> dict[int, tuple[int, int]]:
    """activity id -> (campaign, map index) of every chest the client's maps name (maps with nodes; a campaign
    without nodes may repeat another campaign's ids)."""
    out: dict[int, tuple[int, int]] = {}
    for c in gd.table("campaign"):
        for mi, m in enumerate(c.get("maps") or []):
            aid = int(m.get("rewardPlayerActivityId") or 0)
            if aid and m.get("nodes") and aid not in out:
                out[aid] = (int(c["id"]), mi)
    return out


def chest_of(gd: Gamedata, campaign: int, map_index: int) -> int:
    maps = (gd.by_id("campaign").get(campaign) or {}).get("maps") or []
    return int(maps[map_index].get("rewardPlayerActivityId") or 0) if map_index < len(maps) else 0


def map_battles(gd: Gamedata, campaign: int, map_index: int) -> list[Battle]:
    maps = (gd.by_id("campaign").get(campaign) or {}).get("maps") or []
    if map_index >= len(maps):
        return []
    return [(campaign, map_index, ni, bi) for ni, n in enumerate(maps[map_index].get("nodes") or [])
            for bi in range(len(n.get("battles") or []))]


def problems(gd: Gamedata) -> list[str]:
    """Chests the maps name without a definition, definitions that match no map, rewards gamedata does not know."""
    out = []
    defs = definitions()
    items = gd.by_id("inventoryItem")
    names = {int(c["id"]): c.get("nameKey", "") for c in gd.table("campaign")}
    exp = expected(gd)
    for aid, (cid, mi) in exp.items():
        if aid not in defs:
            out.append(
                f"map chest {aid} ({names.get(cid)}, campaign {cid} map {mi}: gamedata rewardPlayerActivityId) has no "
                f"definition, so every player sees it opened: add an entry to content/campaigns/map_chests.json with "
                f'"activity": {aid}, "campaign": {cid}, "map": {mi}, its name, "required" (the battles on the map: '
                f"{len(map_battles(gd, cid, mi))}) and its reward choices, and list where its rewards come from (or "
                f"that they are an estimate) in docs/DIFFERENCES.md 地圖寶箱")
    for aid, e in defs.items():
        where = (int(e["campaign"]), int(e["map"]))
        if exp.get(aid) != where:
            out.append(f"content/campaigns/map_chests.json: chest {aid} is set on campaign {where[0]} map {where[1]}, "
                       f"but gamedata names it on {exp.get(aid, 'no map')}: fix its campaign / map (or remove it)")
        if not e.get("choices") or any(not c.get("rewards") for c in e["choices"]):
            out.append(f"content/campaigns/map_chests.json: chest {aid} has a choice without rewards")
        for c in e.get("choices", []):
            for r in c.get("rewards", []):
                if int(r["id"]) not in items or int(r.get("count", 0)) <= 0:
                    out.append(f"content/campaigns/map_chests.json: chest {aid} rewards {r} (unknown item or no count)")
    return out


def tile_chest(reward_asset: str | None) -> str:
    """The chest a map tile draws for a map with this gamedata rewardAsset: it when it is a 3D chest, else the
    purple chest (a 2D store option or nothing draws only the rock)."""
    return reward_asset if reward_asset in TILE_CHESTS else DEFAULT_TILE_CHEST


def preview(gd: Gamedata, campaign: int, map_index: int) -> str:
    maps = (gd.by_id("campaign").get(campaign) or {}).get("maps") or []
    return tile_chest(maps[map_index].get("rewardAsset") if map_index < len(maps) else None)


_F_MAP_REWARD_ASSET = flatbuf.field_index("CampaignMap", "rewardAsset")


def serve_tile_chests(buf: bytearray) -> None:
    """Every campaign map's rewardAsset in the served gamedata becomes its tile chest, in place: a claimed chest has
    no activity, so the tile draws this asset (a 2D store option would leave the claimed tile without a chest)."""
    for t in flatbuf.tables_of(buf, "StaticGamedata", frozenset({"CampaignMap"}))["CampaignMap"]:
        pos = flatbuf.field(buf, t, _F_MAP_REWARD_ASSET)
        if pos is not None and (asset := flatbuf.read_string(buf, pos)) and asset not in TILE_CHESTS:
            flatbuf.replace_string(buf, t, _F_MAP_REWARD_ASSET, tile_chest(asset))


def asset_problems(bundles: Any) -> list[str]:
    """The tile chests ship with the client (a missing bundle draws nothing)."""
    return [f"map chest models (map_chests.TILE_CHESTS): bundle {b} is not in the content set, so every map tile would "
            f"draw no chest: build the content set with it (the client data)"
            for b in sorted({a.split("/", 1)[0] for a in TILE_CHESTS}) if b not in bundles]


def activity(gd: Gamedata, aid: int) -> pb.PlayerActivity:
    """The chest's activity as defined, with no progress."""
    e = definitions()[aid]
    a = pb.PlayerActivity(definition_id=aid, name=e.get("name", ""), type=pb.LIFETIME_CHOOSE_REWARD_PLAYER_ACTIVITY,
                          required_value=int(e["required"]), sort_order=int(e.get("sort_order", 0)),
                          deep_link_location=int(e.get("deep_link_location", 0)),
                          deep_link_sublocation=e.get("deep_link_sublocation", ""))
    asset = preview(gd, int(e["campaign"]), int(e["map"]))
    for choice in e["choices"]:
        c = a.reward_choices.add(preview_asset=asset)
        for r in choice.get("rewards", []):
            c.rewards.add(id=int(r["id"]), count=int(r.get("count", 0)))
    return a


def _stars(player: pb.Player) -> dict[Battle, int]:
    out = {}
    for cp in player.campaign_progress:
        ci = cp.campaign_identifier
        out[(ci.campaign_id, ci.map_index, ci.node_index, ci.battle_index)] = cp.star_level
    return out


def _value(gd: Gamedata, a: pb.PlayerActivity, stars: dict[Battle, int]) -> int:
    e = definitions()[a.definition_id]
    keys = map_battles(gd, int(e["campaign"]), int(e["map"]))
    won = sum(1 for k in keys if stars.get(k, 0) >= 1)
    return a.required_value if keys and won == len(keys) else min(won, a.required_value - 1)


def finished(gd: Gamedata, campaign: int, map_index: int, stars: dict[Battle, int]) -> bool:
    keys = map_battles(gd, campaign, map_index)
    return bool(keys) and all(stars.get(k, 0) >= 1 for k in keys)


def _add(gd: Gamedata, player: pb.Player, aid: int, stars: dict[Battle, int]) -> None:
    a = activity(gd, aid)
    a.current_value = _value(gd, a, stars)
    player.activities.append(a)


def _chests(player: pb.Player) -> list[pb.PlayerActivity]:
    return [a for a in player.activities
            if a.definition_id in definitions() and a.type == pb.LIFETIME_CHOOSE_REWARD_PLAYER_ACTIVITY]


def sync(gd: Gamedata, player: pb.Player) -> bool:
    """Every chest of an unfinished map present, stored chests as defined now with the progress the player's battles
    give (a stored higher one kept). True if changed."""
    stars = _stars(player)
    changed = False
    have = set()
    for a in _chests(player):
        have.add(a.definition_id)
        want = activity(gd, a.definition_id)
        want.current_value = max(min(a.current_value, want.required_value), _value(gd, want, stars))
        if want != a:
            a.CopyFrom(want)
            changed = True
    for aid, (cid, mi) in expected(gd).items():
        if aid in definitions() and aid not in have and not finished(gd, cid, mi, stars):
            _add(gd, player, aid, stars)
            changed = True
    return changed


def values(player: pb.Player) -> dict[int, int]:
    """Each chest the player holds -> its progress (current_value): what the client draws it from."""
    return {a.definition_id: a.current_value for a in _chests(player)}


def changed_since(player: pb.Player, told: dict[int, int]) -> list[pb.PlayerActivity]:
    """The chests whose progress differs from what the client was told (`told`, from values)."""
    return [a for a in _chests(player) if told.get(a.definition_id) != a.current_value]


# --- one-time repair ------------------------------------------------------------------------------------------

_SCHEMA = "CREATE TABLE IF NOT EXISTS map_chest_repair (public_id TEXT PRIMARY KEY)"
_READY: dict[int, sqlite3.Connection] = {}


def _conn(game: Game) -> sqlite3.Connection:
    conn = game.db.conn
    if _READY.get(id(conn)) is not conn:
        conn.execute(_SCHEMA)
        _READY[id(conn)] = conn
    return conn


def mark_repaired(game: Game, public_id: str) -> None:
    _conn(game).execute("INSERT OR IGNORE INTO map_chest_repair(public_id) VALUES (?)", (public_id,))


def forget_repair(game: Game, public_id: str) -> None:
    """Tests: make the account one from before the repair."""
    _conn(game).execute("DELETE FROM map_chest_repair WHERE public_id=?", (public_id,))


def repair(game: Game, public_id: str, player: pb.Player) -> bool:
    """Once per account: every chest that was never defined before and is absent comes back (claimable on a finished
    map: nobody could claim it), whatever its map. True if the player changed."""
    conn = _conn(game)
    if conn.execute("SELECT 1 FROM map_chest_repair WHERE public_id=?", (public_id,)).fetchone():
        return False
    gd = game.gamedata
    stars = _stars(player)
    have = {a.definition_id for a in player.activities}
    added = [aid for aid in expected(gd) if aid in definitions() and aid not in have and aid not in LEGACY_DEFINED]
    for aid in added:
        _add(gd, player, aid, stars)
    mark_repaired(game, public_id)
    return bool(added)
