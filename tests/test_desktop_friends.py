"""Arcane Play's "Let friends join" switch (desktop/friends_page.py): what the page shows, who may use it, that the choice
is remembered, and that switching restarts the two servers open to other devices, or closed again."""

from __future__ import annotations

import argparse
import asyncio
import socket
import sys

import pytest

from arcane_server import local
from arcane_server.desktop import launcher, reach
from arcane_server.desktop.friends_page import Friends, FriendsServer
from arcane_server.desktop.paths import Home

VPN = str(reach.VPN_NETWORK[77])
LAN = "192.168.1.20"


def _route(table: dict[str, str]):
    return lambda probe: table.get(probe)


def test_the_addresses_other_devices_can_use():
    both = _route({reach.VPN_PROBE: VPN, reach.INTERNET_PROBE: LAN})
    assert reach.addresses(both) == [reach.Address("vpn", VPN), reach.Address("network", LAN)]
    # no VPN: its probe leaves through the home network, whose address is no VPN address
    assert reach.addresses(_route({reach.VPN_PROBE: LAN, reach.INTERNET_PROBE: LAN})) == [reach.Address("network", LAN)]
    # a provider that hands out the same range to its customers: one address, on the network it is on
    assert reach.addresses(_route({reach.VPN_PROBE: VPN, reach.INTERNET_PROBE: VPN})) == [reach.Address("network", VPN)]
    assert reach.addresses(_route({})) == []
    assert reach.addresses(_route({reach.INTERNET_PROBE: "127.0.0.1"})) == []


def test_the_choice_is_remembered(tmp_path):
    path = tmp_path / "settings.json"
    f = Friends(path, {})
    assert not f.on and not f.locked and f.server_settings() == {}
    f.switch(True)
    assert f.changed.is_set()
    again = Friends(path, {})
    assert again.on and again.server_settings() == {"ARCANE_HOST": "0.0.0.0", "ARCANE_LOCAL_WEB_CONTENT": "1"}
    again.switch(False)
    assert not Friends(path, {}).on


@pytest.mark.parametrize("text", ["", "not json", "[]", '{"friends": "yes"}'])
def test_a_broken_settings_file_leaves_it_off(tmp_path, text):
    (tmp_path / "settings.json").write_text(text, encoding="utf-8")
    assert not Friends(tmp_path / "settings.json", {}).on


def test_a_listen_address_given_outside_the_app_wins(tmp_path):
    for host, on in (("0.0.0.0", True), ("127.0.0.1", False)):
        f = Friends(tmp_path / "settings.json", {"ARCANE_HOST": host})
        assert f.locked and f.on is on and f.server_settings() == {}
        with pytest.raises(ValueError):
            f.switch(not on)


async def _page(aiohttp_client, tmp_path, environ=None, found=(reach.Address("vpn", VPN), reach.Address("network", LAN))):
    friends = Friends(tmp_path / "settings.json", environ or {})
    server = FriendsServer(friends, game_port=18080, addresses=lambda: list(found))
    client = await aiohttp_client(server.app)
    server.port = client.server.port
    return friends, client, {"Host": f"localhost:{server.port}"}


async def test_the_page_switches_it_and_lists_the_addresses(aiohttp_client, tmp_path):
    friends, c, h = await _page(aiohttp_client, tmp_path)
    page = await c.get("/", headers=h)
    assert page.status == 200 and "Let friends join" in await page.text()
    state = await (await c.get("/state", headers=h)).json()
    assert state == {"on": False, "locked": False, "ready": False, "addresses": [],
                     "play": "http://localhost:18080/play/?connect"}
    assert (await c.post("/switch", json={"on": True}, headers=h)).status == 200
    assert friends.on
    friends.ready = True
    state = await (await c.get("/state", headers=h)).json()
    assert state["on"] and state["ready"]
    assert state["addresses"] == [{"kind": "vpn", "url": f"http://{VPN}:18080"},
                                  {"kind": "network", "url": f"http://{LAN}:18080"}]
    qr = await c.get("/qr/network.png", headers=h)
    assert qr.content_type == "image/png" and (await qr.read()).startswith(b"\x89PNG")
    assert (await c.get("/qr/other.png", headers=h)).status == 404


async def test_the_page_refuses_nonsense_and_a_locked_switch(aiohttp_client, tmp_path):
    friends, c, h = await _page(aiohttp_client, tmp_path)
    for body in ({}, {"on": "yes"}, []):
        assert (await c.post("/switch", json=body, headers=h)).status == 400
    assert (await c.post("/switch", data=b"{", headers=h)).status == 400
    assert not friends.on
    _, c, h = await _page(aiohttp_client, tmp_path, {"ARCANE_HOST": "0.0.0.0"})
    assert (await c.post("/switch", json={"on": False}, headers=h)).status == 409


async def test_only_this_computers_browser_can_use_the_page(aiohttp_client, tmp_path):
    friends, c, h = await _page(aiohttp_client, tmp_path)
    assert (await c.get("/state", headers={"Host": f"evil.example:{c.server.port}"})).status == 403
    r = await c.post("/switch", json={"on": True}, headers={**h, "Origin": "https://evil.example"})
    assert r.status == 403 and not friends.on


# --- the launcher ----------------------------------------------------------------------------------------------------

# says where it would listen, as the servers do, then runs until it is stopped
FAKE = ("import os, time; print('======== Running on', os.environ['ARCANE_HOST'], os.environ['ARCANE_LOCAL_WEB_CONTENT'],"
        " '========', flush=True); time.sleep(600)")


def _free_ports(n: int) -> int:
    for _ in range(50):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port + n < 65535 and all(launcher.port_free(port + i) for i in range(n)):
            return port
    raise AssertionError("no free ports")


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The launcher on a set-up home, with stand-ins for the two servers."""
    monkeypatch.delenv("ARCANE_HOST", raising=False)
    monkeypatch.delenv("ARCANE_LOCAL_WEB_CONTENT", raising=False)
    monkeypatch.setattr(launcher, "needs_setup", lambda home: (False, False))
    monkeypatch.setattr(local, "checks", lambda **kw: [])
    monkeypatch.setattr(local, "battle_secret", lambda: "s")
    monkeypatch.setattr(local, "servers", lambda: [local.Child(n, (sys.executable, "-c", FAKE)) for n in ("game", "battle")])
    home = Home(tmp_path)
    port = _free_ports(3)
    lines: list[str] = []
    out = launcher.Tee()
    out.write = lambda s: lines.append(s) or len(s)
    opened: list[str] = []
    links = launcher.Links(port)
    args = argparse.Namespace(port=port, web_client=tmp_path, no_browser=False)

    async def wait_for(what, count=1):
        async with asyncio.timeout(20):
            while sum(what in line for line in lines) < count:
                await asyncio.sleep(0.02)

    def start(stop):
        return asyncio.create_task(launcher.run(args, home, stop, out, opened.append, links))

    return argparse.Namespace(home=home, port=port, lines=lines, opened=opened, links=links, start=start, wait_for=wait_for)


async def test_switching_restarts_the_servers_for_other_devices(app, aiohttp_client):
    import aiohttp

    stop = asyncio.Event()
    task = app.start(stop)
    await app.wait_for("Running on 127.0.0.1 1", 2)
    assert app.opened == [app.links.play]  # as before: straight into the game
    assert app.links.friends == f"http://localhost:{app.port + 2}/"
    assert any(app.links.friends in line for line in app.lines)  # Windows and Linux: the console says where the switch is
    async with aiohttp.ClientSession() as s:
        async def switch(on):
            assert (await s.post(app.links.friends + "switch", json={"on": on})).status == 200

        await switch(True)
        # this computer's own browser goes on reading the content set, so the host can play here as well
        await app.wait_for("Running on 0.0.0.0 1", 2)
        async with asyncio.timeout(10):
            while not (await (await s.get(app.links.friends + "state")).json())["ready"]:
                await asyncio.sleep(0.02)
        await switch(False)
        await app.wait_for("Running on 127.0.0.1 1", 4)
    assert app.opened == [app.links.play]  # a restart opens nothing
    stop.set()
    assert await asyncio.wait_for(task, 20) == 0


async def test_with_friends_on_the_app_opens_the_address_page(app):
    Friends(app.home.settings_file, {}).switch(True)
    stop = asyncio.Event()
    task = app.start(stop)
    await app.wait_for("Running on 0.0.0.0 1", 2)
    async with asyncio.timeout(10):
        while not app.opened:
            await asyncio.sleep(0.02)
    assert app.opened == [app.links.friends]
    stop.set()
    assert await asyncio.wait_for(task, 20) == 0


async def test_the_switchs_port_in_use_does_not_keep_the_game_from_starting(app):
    with socket.socket() as s:
        s.bind(("127.0.0.1", app.port + 2))
        s.listen()
        stop = asyncio.Event()
        task = app.start(stop)
        await app.wait_for("Running on 127.0.0.1 1", 2)
        assert app.links.friends and app.links.friends != f"http://localhost:{app.port + 2}/"
        stop.set()
        assert await asyncio.wait_for(task, 20) == 0
