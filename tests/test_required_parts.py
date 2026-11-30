"""required_parts: the one list of parts every mode instance needs; the startup check lists every gap at once."""

from __future__ import annotations

from arcane_server import required_parts as rp


def test_every_instance_has_its_parts_or_a_documented_reason(server):
    from arcane_server.app import GAME

    assert rp.problems(server.server.app[GAME]) == []


def test_parts_cover_every_mode_and_reasons_are_given():
    modes = {p.mode for p in rp.PARTS}
    assert {"event tower", "scheduled event", "raid", "leaderboard contest", "login calendar", "exchange",
            "passport season", "showdown season", "summoner challenge"} <= modes
    assert len({(p.mode, p.name) for p in rp.PARTS}) == len(rp.PARTS)
    assert all(reason.strip() for reason in rp.DOCUMENTED_GAPS.values())
    assert {mode for mode, _, _ in rp.DOCUMENTED_GAPS} <= modes


def test_a_filled_documented_gap_must_be_removed(server, monkeypatch):
    from arcane_server.app import GAME

    monkeypatch.setitem(rp.DOCUMENTED_GAPS, ("raid", "exchange", "raid 1"), "test")
    assert [p for p in rp.problems(server.server.app[GAME]) if "no longer missing" in p]
