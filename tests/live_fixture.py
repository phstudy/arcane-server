"""A filled content/live/ for tests (hand-written; the shipped files are empty)."""

from __future__ import annotations

TAKEOVER = {"begin": 0, "end": 0,
            "home": {"home_pvp_asset": "test_takeover/home", "pvp_pack_asset": "test_takeover/pack"},
            "lobby": {"left_banner_asset": "test_takeover/left", "left_banner_text": "TEST_LEFT",
                      "right_banner_asset": "test_takeover/right", "right_banner_text": "TEST_RIGHT",
                      "pack_asset": "test_takeover/lobby_pack"},
            "pack_items": [13]}


def fill(monkeypatch, takeovers=None, info_events=None, carousel=None, store_tabs=None, achievements=None) -> None:
    from arcane_server import live_content

    docs = {live_content.TAKEOVERS: {"takeovers": takeovers or []},
            live_content.INFO_EVENTS: {"info_events": info_events or []},
            live_content.CAROUSEL: {"custom_items": carousel or []},
            live_content.EVENT_STORE_TABS: {"event_group_store_tabs": store_tabs or {}},
            live_content.ACHIEVEMENTS: {"achievements": achievements or []}}
    monkeypatch.setattr(live_content, "_doc", docs.__getitem__)
