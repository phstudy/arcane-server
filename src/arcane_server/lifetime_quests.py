"""Built-in Lifetime quests (content/home/lifetime_quests.json): the Quests screen's Lifetime tab.

Each quest line chains its stages one at a time: claiming stage N hands out stage N+1. State-derived lines (player
level, heroes/villains/spells collected, friends, campaign maps cleared, Arena league score, units at gear tier)
read the player's current state so existing players receive credit immediately; event-counted lines (Towers, daily
check-in, exchange purchases, store packs) accumulate via inbox_store.record_daily.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any

from arcane_server import content_data
from arcane_server.proto import serverproto_pb2 as pb

if TYPE_CHECKING:
    from arcane_server.rpc import Session

PATH = "home/lifetime_quests.json"
HERO_CATEGORY = 5785710300459637
VILLAIN_CATEGORY = 614606076824576

STATE_KINDS = frozenset({
    "player_level",
    "collect_heroes",
    "collect_villains",
    "collect_spells",
    "add_friends",
    "campaign_map",
    "pvp_score",
    "units_at_gear_tier",
})


@dataclass(frozen=True)
class Stage:
    line: str
    kind: str
    activity: pb.PlayerActivity
    campaign: int = 0
    map_index: int = 0
    gear_tier: int = 0


@dataclass(frozen=True)
class Line:
    name: str
    kind: str
    stages: tuple[Stage, ...]


def _parse_stage(line_name: str, kind: str, d: dict[str, Any]) -> Stage:
    a = content_data.parse(d["activity"], pb.PlayerActivity)
    a.type = pb.LIFETIME_PLAYER_ACTIVITY
    return Stage(
        line=line_name,
        kind=kind,
        activity=a,
        campaign=int(d.get("campaign", 0)),
        map_index=int(d.get("map", 0)),
        gear_tier=int(d.get("gear_tier", 0)),
    )


@cache
def lines() -> tuple[Line, ...]:
    """Every built-in lifetime quest line, in content order (read once, as content_data.doc; a stage's activity is
    copied, never changed)."""
    out: list[Line] = []
    for entry in content_data.doc(PATH)["lines"]:
        name = str(entry["line"])
        kind = str(entry["kind"])
        stages = tuple(_parse_stage(name, kind, s) for s in entry["stages"])
        out.append(Line(name=name, kind=kind, stages=stages))
    return tuple(out)


@cache
def all_stages() -> tuple[Stage, ...]:
    """Every stage across every built-in lifetime quest line."""
    return tuple(s for ln in lines() for s in ln.stages)


@cache
def _stage_index() -> tuple[dict[int, Stage], dict[tuple[str, str], Stage]]:
    stages = all_stages()
    return {s.activity.definition_id: s for s in stages}, {(s.activity.name, s.activity.description): s for s in stages}


def event_kinds() -> frozenset[str]:
    """Event-counted lifetime quest kinds (progressed by inbox_store.record_daily)."""
    return frozenset(ln.kind for ln in lines() if ln.kind not in STATE_KINDS)


def state_value(session: "Session", stage: Stage) -> int | None:
    """Current progress for a state-derived lifetime stage, or None for event-counted stages."""
    kind = stage.kind
    if kind not in STATE_KINDS:
        return None
    p = session.player
    if kind == "player_level":
        return int(p.level)
    if kind in ("collect_heroes", "collect_villains"):
        cat = HERO_CATEGORY if kind == "collect_heroes" else VILLAIN_CATEGORY
        units = session.game.gamedata.by_id("unit")
        return sum(1 for u in p.unit_inventory if cat in (units.get(int(u.definition_id), {}).get("categories") or ()))
    if kind == "collect_spells":
        return len(p.spell_inventory)
    if kind == "add_friends":
        from arcane_server.handlers import friends

        return friends.friend_count(session.game, session.public_id)
    if kind == "campaign_map":
        return sum(
            1 for cp in p.campaign_progress
            if cp.campaign_identifier.campaign_id == stage.campaign
            and cp.campaign_identifier.map_index == stage.map_index
            and cp.star_level > 0
        )
    if kind == "pvp_score":
        ps = p.pvp_score
        return max(int(ps.current_season_score), int(ps.current_season_high_score), int(ps.lifetime_score))
    if kind == "units_at_gear_tier":
        return sum(1 for u in p.unit_inventory if int(u.gear_tier) >= stage.gear_tier)
    return None


def refresh_state(session: Session) -> list[pb.PlayerActivity]:
    """Brings every held state-derived lifetime stage up to the player's state now (its level, the heroes it holds,
    its friends, ...); returns the activities whose progress rose, which the client has not been told yet. A held
    stage is found by its definition id, else by its name and description (an imported account's may carry others)."""
    by_id, by_desc = _stage_index()
    risen = []
    for a in session.player.activities:
        if a.type != pb.LIFETIME_PLAYER_ACTIVITY:
            continue
        stage = by_id.get(a.definition_id) or by_desc.get((a.name, a.description))
        if stage is None or stage.kind not in STATE_KINDS:
            continue
        val = state_value(session, stage) or 0
        if val > a.current_value:
            a.current_value = val
            risen.append(a)
    return risen


def problems(daily_kinds: set[str]) -> list[str]:
    """Startup check: every line parses, has unique definition_ids, and uses a known state or daily kind."""
    out: list[str] = []
    seen_ids: set[int] = set()
    try:
        loaded = lines()
    except Exception as e:
        return [f"content/{PATH}: {e}"]
    valid_kinds = STATE_KINDS | daily_kinds
    for ln in loaded:
        if ln.kind not in valid_kinds:
            out.append(f"content/{PATH}: line {ln.name!r} has unknown kind {ln.kind!r}")
        for s in ln.stages:
            did = int(s.activity.definition_id)
            if did in seen_ids:
                out.append(f"content/{PATH}: duplicate definition_id {did}")
            seen_ids.add(did)
    return out
