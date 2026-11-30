"""Live content an operator schedules (content/live/): empty, nothing changes; filled, the client gets it."""

from __future__ import annotations

from live_fixture import TAKEOVER, fill

from arcane_server import clock, live_content
from arcane_server.proto import serverproto_pb2 as pb


def test_shipped_live_content_is_empty_and_valid():
    assert live_content.problems() == []
    assert live_content.takeover(clock.now()) is None
    assert not live_content.info_events(clock.now()) and not live_content.carousel_items(clock.now())


def test_bad_entries_are_startup_problems(monkeypatch):
    fill(monkeypatch, info_events=[{"no_such_field": 1}], store_tabs={"x": "y"})
    assert len(live_content.problems()) == 2


def test_takeovers_run_in_their_window(monkeypatch):
    fill(monkeypatch, takeovers=[dict(TAKEOVER, begin=100, end=200)])
    assert live_content.takeover(99) is None and live_content.takeover(200) is None
    assert live_content.takeover(150).home.home_pvp_asset == "test_takeover/home"


async def test_a_takeover_themes_the_pvp_tiles_and_lobby(client, monkeypatch):
    assert await client.call("home_pvp", pb.HomePvpRequest(), pb.HomePvpResponse) == pb.HomePvpResponse()
    fill(monkeypatch, takeovers=[TAKEOVER])
    home = await client.call("home_pvp", pb.HomePvpRequest(), pb.HomePvpResponse)
    assert (home.home_pvp_asset, home.pvp_pack_asset) == ("test_takeover/home", "test_takeover/pack")
    via_home = await client.call("home", pb.HomeRequest(home_pvp=pb.HomePvpRequest()), pb.HomeResponse)
    assert via_home.home_pvp.home_pvp_asset == "test_takeover/home"
    lobby = await client.call("pvp_lobby", pb.PvpLobbyRequest(), pb.PvpLobbyResponse)
    assert (lobby.left_banner_text, lobby.right_banner_asset, lobby.pack_asset) == (
        "TEST_LEFT", "test_takeover/right", "test_takeover/lobby_pack")
    found = await client.call("item_find", pb.ItemFindRequest(item_id=13), pb.ItemFindResponse)
    assert found.pvp_pack and found.pvp_pack_asset == "test_takeover/pack"


async def test_info_events_and_carousel_cards(client, monkeypatch):
    now = clock.now()
    fill(monkeypatch,
         info_events=[{"content_id": "7", "name": "TEST_INFO", "begin_timestamp": str(now - 10), "end_timestamp": "0",
                       "deep_link_location": "10"},
                      {"content_id": "8", "name": "TEST_OVER", "begin_timestamp": "1", "end_timestamp": "2"}],
         carousel=[{"name_key": "TEST_CARD", "image_path": "test/card", "deep_link_location": 10, "priority": 1},
                   {"name_key": "TEST_EXPIRED", "expiry": "1"}])
    events = await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    assert [e.name for e in events.info_events] == ["TEST_INFO"]
    cards = await client.call("get_carousel_items", pb.CarouselItemsRequest(), pb.CarouselItemsResponse)
    assert [c.name_key for c in cards.custom_items] == ["TEST_CARD"]


async def test_an_event_group_links_its_store_tab(client, monkeypatch):
    events = await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    assert events.event_groups and not any(g.store_deep_link_tab_id for g in events.event_groups)
    gid = events.event_groups[0].content_id
    fill(monkeypatch, store_tabs={str(gid): 4325587714717846})
    events = await client.call("get_scheduled_events", pb.GetScheduledEventsRequest(), pb.GetScheduledEventsResponse)
    assert next(g for g in events.event_groups if g.content_id == gid).store_deep_link_tab_id == 4325587714717846
