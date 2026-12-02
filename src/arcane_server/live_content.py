"""Live content an operator schedules (content/live/, docs/live-content.md): what the original servers decided from
day to day and the client cannot tell us, so it ships empty and nothing shows until an operator fills it.

- pvp_takeovers.json: themed PvP seasons ("takeovers"): their home tile and lobby art, the pack art on the results
  screen and the items of their pack (the FIND popup's arena pack row).
- info_events.json: info-only tiles in the events list (InfoEvent: a name, art, showcase items, a deep link).
- carousel.json: home carousel cards that deep-link anywhere (CarouselCustomItem), beside the store's.
- event_store_tabs.json: the store tab an event group's screen links to (EventGroup.store_deep_link_tab_id).
- achievements.json: lifetime quests (the Quests screen's Lifetime tab; handlers/inbox_store.py), each progressed by
  one of the daily quests' kinds and claimed once per account.

Times are game time (epoch seconds of the game calendar, clock.py); an end of 0 never ends.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from arcane_server import content_data
from arcane_server.proto import serverproto_pb2 as pb

TAKEOVERS = "live/pvp_takeovers.json"
INFO_EVENTS = "live/info_events.json"
CAROUSEL = "live/carousel.json"
EVENT_STORE_TABS = "live/event_store_tabs.json"
ACHIEVEMENTS = "live/achievements.json"


def _doc(rel: str) -> Any:
    return content_data.doc(rel)


def _messages[M](rel: str, key: str, msg_type: type[M]) -> list[M]:
    return [content_data.parse(d, msg_type) for d in _doc(rel)[key]]


def _active(begin: int, end: int, now: int) -> bool:
    return begin <= now and (not end or now < end)


@dataclass
class Takeover:
    begin: int
    end: int
    home: pb.HomePvpResponse
    lobby: pb.PvpLobbyResponse
    pack_items: list[int] = field(default_factory=list)


def _takeover(d: dict[str, Any]) -> Takeover:
    return Takeover(int(d.get("begin", 0)), int(d.get("end", 0)),
                    content_data.parse(d.get("home") or {}, pb.HomePvpResponse),
                    content_data.parse(d.get("lobby") or {}, pb.PvpLobbyResponse),
                    [int(i) for i in d.get("pack_items") or []])


def takeovers() -> list[Takeover]:
    """Every PvP takeover of the content, in order."""
    return [_takeover(d) for d in _doc(TAKEOVERS)["takeovers"]]


def takeover(now: int) -> Takeover | None:
    """The PvP takeover running at `now` (the first that does)."""
    return next((t for t in takeovers() if _active(t.begin, t.end, now)), None)


def home_pvp(now: int) -> pb.HomePvpResponse:
    t = takeover(now)
    return pb.HomePvpResponse() if t is None else t.home


def pvp_lobby(now: int) -> pb.PvpLobbyResponse:
    t = takeover(now)
    return pb.PvpLobbyResponse() if t is None else t.lobby


def takeover_result(now: int) -> pb.PvpTakeoverResultResponse | None:
    """What a PvP / Summoner Showdown result carries during a takeover: its pack art (the results' reward widget)."""
    t = takeover(now)
    if t is None or not t.home.pvp_pack_asset:
        return None
    return pb.PvpTakeoverResultResponse(pvp_pack_asset=t.home.pvp_pack_asset)


def info_events(now: int) -> list[pb.InfoEvent]:
    return [e for e in _messages(INFO_EVENTS, "info_events", pb.InfoEvent)
            if _active(e.begin_timestamp, e.end_timestamp, now)]


def carousel_items(now: int) -> list[pb.CarouselCustomItem]:
    return [c for c in _messages(CAROUSEL, "custom_items", pb.CarouselCustomItem)
            if not c.expiry or now < c.expiry]


def _achievement(d: dict[str, Any]) -> tuple[str, pb.PlayerActivity]:
    a = content_data.parse(d["activity"], pb.PlayerActivity)
    a.type = pb.LIFETIME_PLAYER_ACTIVITY
    return str(d["kind"]), a


def achievements() -> list[tuple[str, pb.PlayerActivity]]:
    """(the kind that progresses it, the lifetime PlayerActivity) of every achievement."""
    return [_achievement(d) for d in _doc(ACHIEVEMENTS)["achievements"]]


def event_store_tab(group_id: int) -> int:
    return int(_doc(EVENT_STORE_TABS)["event_group_store_tabs"].get(str(group_id), 0))


def problems() -> list[str]:
    """Startup check: every entry parses as its message."""
    out = []
    for rel, key, parse in ((TAKEOVERS, "takeovers", _takeover),
                            (INFO_EVENTS, "info_events", lambda d: content_data.parse(d, pb.InfoEvent)),
                            (CAROUSEL, "custom_items", lambda d: content_data.parse(d, pb.CarouselCustomItem)),
                            (ACHIEVEMENTS, "achievements", _achievement)):
        for i, d in enumerate(_doc(rel)[key]):
            try:
                parse(d)
            except Exception as e:  # json_format.ParseError and bad values alike
                out.append(f"content/{rel} {key}[{i}]: {e}")
    for gid, tab in _doc(EVENT_STORE_TABS)["event_group_store_tabs"].items():
        if not (gid.isdigit() and isinstance(tab, int)):
            out.append(f"content/{EVENT_STORE_TABS}: {gid!r}: {tab!r} is not <event group id>: <store tab id>")
    return out
