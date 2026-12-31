"""The desktop app (arcane_server.desktop): its data folder per OS, the first-run setup page (uploads, the setup run,
what it refuses), and the launcher's start without a browser client."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from arcane_server.desktop import setup_page
from arcane_server.desktop.paths import Home, default_home
from arcane_server.desktop.setup_page import Jobs, Needs, SetupServer, safe_relative


def test_the_data_folder_is_the_os_per_user_app_data_folder():
    assert default_home("darwin", {"HOME": "/h"}) == Path("/h/Library/Application Support/arcane-play")
    assert default_home("win32", {"HOME": "C:/h", "LOCALAPPDATA": "C:/h/AppData/Local"}) == \
        Path("C:/h/AppData/Local/arcane-play")
    assert default_home("win32", {"HOME": "C:/h"}) == Path("C:/h/AppData/Local/arcane-play")
    assert default_home("linux", {"HOME": "/h"}) == Path("/h/.local/share/arcane-play")
    assert default_home("linux", {"HOME": "/h", "XDG_DATA_HOME": "/x"}) == Path("/x/arcane-play")
    assert default_home("darwin", {"HOME": "/h", "ARCANE_HOME": "/elsewhere"}) == Path("/elsewhere")
    home = Home(Path("/h"))
    assert home.environ() == {"ARCANE_VAR_DIR": str(Path("/h/var")), "ARCANE_DATA_DIR": str(Path("/h/data"))}


def test_upload_paths_stay_inside_the_upload_folder():
    assert safe_relative("set/assets/a.bundle").parts == ("set", "assets", "a.bundle")
    assert safe_relative("set\\gamedata\\x.bin").parts == ("set", "gamedata", "x.bin")
    for bad in ("../x", "/etc/passwd", "a/../../b", "", "C:/x", "..", "a/.."):
        assert safe_relative(bad) is None, bad


class Recorder:
    def __init__(self, engine_problems=(), content_problems=()):
        self.calls: list[tuple[str, Path, list[str]]] = []
        self.engine_problems, self.content_problems = list(engine_problems), list(content_problems)

    def jobs(self) -> Jobs:
        def files(p: Path) -> list[str]:
            return sorted(str(f.relative_to(p)).replace("\\", "/") for f in p.rglob("*") if f.is_file()) \
                if p.is_dir() else [p.read_text(encoding="utf-8")]

        def engine(apk: Path) -> list[str]:
            self.calls.append(("engine", apk, files(apk)))
            return self.engine_problems

        def content(src: Path) -> list[str]:
            self.calls.append(("content", src, files(src)))
            return self.content_problems

        return Jobs(engine, content)


async def _client(aiohttp_client, tmp_path, needs: Needs, rec: Recorder):
    server = SetupServer(tmp_path / "upload", needs, rec.jobs(), port=0)
    client = await aiohttp_client(server.app)
    server.port = client.server.port
    client.headers = {"Host": f"localhost:{server.port}"}
    return server, client


async def _wait(server: SetupServer) -> dict:
    if server._task:
        await server._task
    return server.state.json()


async def test_first_run_uploads_the_apk_and_a_folder_then_sets_up(aiohttp_client, tmp_path):
    rec = Recorder()
    server, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=True), rec)
    h = c.headers
    state = await (await c.get("/setup/state", headers=h)).json()
    assert state["needs"] == {"apk": True, "content": True} and state["step"] == "waiting"
    assert (await c.post("/setup/begin", json={"apk": 3, "content": 10}, headers=h)).status == 200
    assert (await c.put("/setup/upload/apk", data=b"apk", headers=h)).status == 200
    for path, body in (("set/asset_bundle_metadata.json", b"{}"), ("set/assets/a%20b.bundle", b"x"),
                       ("set/gamedata/gamedata-static.bin", b"g")):
        assert (await c.put(f"/setup/upload/content/{path}", data=body, headers=h)).status == 200
    # the run waits for nothing it was not given
    assert (await c.post("/setup/run", json={"content": "zip"}, headers=h)).status == 400
    assert (await c.post("/setup/run", json={"content": "folder"}, headers=h)).status == 200
    state = await _wait(server)
    assert state["step"] == "done" and server.done.is_set()
    assert rec.calls[0] == ("engine", tmp_path / "upload" / "game.apk", ["apk"])
    assert rec.calls[1] == ("content", tmp_path / "upload" / "content",
                            ["set/asset_bundle_metadata.json", "set/assets/a b.bundle", "set/gamedata/gamedata-static.bin"])
    assert not (tmp_path / "upload").exists()  # the uploads are gone once imported


async def test_the_page_learns_the_setup_is_done_before_the_server_closes(aiohttp_client, tmp_path, monkeypatch):
    """The game servers take the setup server's port: it stays until the page has read "done" (or a few seconds),
    else the page's next poll failed and it showed "Failed to fetch" while the game started (seen on Windows)."""
    import asyncio

    from arcane_server.desktop import setup_page

    rec = Recorder()
    server, c = await _client(aiohttp_client, tmp_path, Needs(apk=False, content=True), rec)
    h = c.headers
    await c.post("/setup/begin", json={"apk": 0, "content": 1}, headers=h)
    await c.put("/setup/upload/content.zip", data=b"zip", headers=h)
    await c.post("/setup/run", json={"content": "zip"}, headers=h)
    await _wait(server)
    closing = asyncio.create_task(server.close())
    await asyncio.sleep(0.2)
    assert not closing.done()  # waits for the page
    assert (await (await c.get("/setup/state", headers=h)).json())["step"] == "done"
    await asyncio.wait_for(closing, 2)
    # a page that is gone: the server closes after DONE_GRACE all the same
    monkeypatch.setattr(setup_page, "DONE_GRACE", 0.1)
    server2, _ = await _client(aiohttp_client, tmp_path / "2", Needs(apk=False, content=False), rec)
    server2.done.set()
    await asyncio.wait_for(server2.close(), 2)


async def test_a_zip_alone_when_only_the_content_set_is_missing(aiohttp_client, tmp_path):
    rec = Recorder()
    server, c = await _client(aiohttp_client, tmp_path, Needs(apk=False, content=True), rec)
    h = c.headers
    await c.post("/setup/begin", json={"content": 4}, headers=h)
    await c.put("/setup/upload/content.zip", data=b"zip!", headers=h)
    assert (await c.post("/setup/run", json={"content": "zip"}, headers=h)).status == 200
    assert (await _wait(server))["step"] == "done"
    assert [(k, s.name) for k, s, _ in rec.calls] == [("content", "content.zip")]


async def test_a_failed_import_shows_its_problems_and_can_be_retried(aiohttp_client, tmp_path):
    rec = Recorder(content_problems=["missing gamedata gamedata/gamedata-static.bin"])
    server, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=True), rec)
    h = c.headers
    await c.post("/setup/begin", json={}, headers=h)
    await c.put("/setup/upload/apk", data=b"apk", headers=h)
    await c.put("/setup/upload/content.zip", data=b"zip", headers=h)
    await c.post("/setup/run", json={"content": "zip"}, headers=h)
    state = await _wait(server)
    assert state["step"] == "error" and state["problems"] == ["missing gamedata gamedata/gamedata-static.bin"]
    assert state["needs"] == {"apk": False, "content": True}  # the battle host is done: not asked for again
    assert not server.done.is_set()
    rec.content_problems = []
    await c.post("/setup/begin", json={}, headers=h)
    await c.put("/setup/upload/content.zip", data=b"zip2", headers=h)
    await c.post("/setup/run", json={"content": "zip"}, headers=h)
    assert (await _wait(server))["step"] == "done"
    assert [k for k, _, _ in rec.calls] == ["engine", "content", "content"]


async def test_a_job_that_raises_is_an_error_on_the_page(aiohttp_client, tmp_path):
    def boom(_):
        raise RuntimeError("disk on fire")

    server, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=False), Recorder())
    server.jobs = Jobs(boom, boom)
    await c.post("/setup/begin", json={}, headers=c.headers)
    await c.put("/setup/upload/apk", data=b"apk", headers=c.headers)
    await c.post("/setup/run", json={}, headers=c.headers)
    assert (await _wait(server))["problems"] == ["RuntimeError: disk on fire"]


async def test_not_enough_free_space_is_refused_before_uploading(aiohttp_client, tmp_path, monkeypatch):
    from arcane_server.downloads import DownloadError

    def full(folder, need, what):
        raise DownloadError(f"{what} needs {need} bytes")

    monkeypatch.setattr(setup_page, "ensure_free_space", full)
    _, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=True), Recorder())
    r = await c.post("/setup/begin", json={"apk": 100, "content": 1000}, headers=c.headers)
    assert r.status == 507 and (await r.json())["error"] == "the setup needs 2300 bytes"


async def test_only_this_computers_browser_can_use_it(aiohttp_client, tmp_path):
    _, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=True), Recorder())
    port = c.server.port
    assert (await c.get("/setup/state", headers={"Host": f"evil.example:{port}"})).status == 403  # DNS rebinding
    r = await c.post("/setup/begin", json={}, headers={"Host": f"localhost:{port}", "Origin": "https://evil.example"})
    assert r.status == 403
    r = await c.post("/setup/begin", json={}, headers={"Host": f"127.0.0.1:{port}", "Origin": f"http://localhost:{port}"})
    assert r.status == 200
    r = await c.put("/setup/upload/content/..%2F..%2Fescape", data=b"x", headers={"Host": f"localhost:{port}"})
    assert r.status in (400, 404) and not (tmp_path / "escape").exists()


async def test_the_page_and_the_redirects(aiohttp_client, tmp_path):
    _, c = await _client(aiohttp_client, tmp_path, Needs(apk=True, content=True), Recorder())
    page = await c.get("/setup/", headers=c.headers)
    assert page.status == 200 and "webkitdirectory" in await page.text()
    for path in ("/", "/play/", "/play/index.html"):
        r = await c.get(path, headers=c.headers, allow_redirects=False)
        assert r.status == 302 and r.headers["Location"] == "/setup/"


def test_launcher_without_a_browser_client_says_so(tmp_path, monkeypatch, capsys):
    from arcane_server.desktop import launcher

    monkeypatch.setattr(launcher, "ports_free", lambda port: True)
    args = launcher.argparse.Namespace(port=18080, web_client=None, no_browser=True)
    out = launcher.Tee()
    lines = []
    out.write = lambda s: lines.append(s) or len(s)
    rc = asyncio.run(launcher.run(args, Home(tmp_path), asyncio.Event(), out, lambda url: None, launcher.Links(18080)))
    assert rc == 1 and "no browser client" in "".join(lines)


def test_launcher_opens_the_running_game_when_its_port_is_taken(tmp_path, monkeypatch):
    from arcane_server.desktop import launcher

    monkeypatch.setattr(launcher, "ports_free", lambda port: False)
    opened, lines = [], []
    out = launcher.Tee()
    out.write = lambda s: lines.append(s) or len(s)
    args = launcher.argparse.Namespace(port=18080, web_client=None, no_browser=False)
    assert asyncio.run(launcher.run(args, Home(tmp_path), asyncio.Event(), out, opened.append, launcher.Links(18080))) == 0
    assert opened == ["http://localhost:18080/play/?connect"] and "running already" in "".join(lines)


def test_a_port_the_game_closed_seconds_ago_is_free():
    """Reopening the game right after Ctrl-C: the port's last connections are in TIME_WAIT. The servers (aiohttp, through
    asyncio's create_server) can bind it then, so the launcher's check must agree instead of reporting the game as
    running already; a port something still listens on stays taken."""
    import socket

    from arcane_server.desktop import launcher

    async def serve_then_close() -> int:
        served = asyncio.Event()

        async def handle(reader, writer):  # the server closes first, as the game does at Ctrl-C: TIME_WAIT is on its side
            writer.close()
            served.set()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        assert not launcher.port_free(port)  # listening: taken
        with socket.create_connection(("127.0.0.1", port), timeout=10) as client:
            await served.wait()
            client.recv(1)  # the server's FIN
        server.close()
        await server.wait_closed()
        return port

    port = asyncio.run(serve_then_close())
    assert launcher.port_free(port)

    async def bind_as_the_servers_do() -> None:  # and the servers can really take it now
        server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", port)
        server.close()
        await server.wait_closed()

    asyncio.run(bind_as_the_servers_do())


def test_setup_state_is_plain_json():
    s = setup_page.State(Needs(apk=True, content=False), step="error", message="m", problems=[str(i) for i in range(50)])
    data = json.loads(json.dumps(s.json()))
    assert len(data["problems"]) == 30 and data["needs"] == {"apk": True, "content": False}


@pytest.mark.parametrize("role, module", [("serve-game", "arcane_server.__main__"),
                                          ("serve-battle", "arcane_server.battle_server.__main__")])
def test_the_servers_write_line_by_line(role, module, monkeypatch):
    """The app learns that the game is up from the server's "Running on" line: a child of the frozen app (which does
    not read PYTHONUNBUFFERED) must not hold its output in a buffer until it exits, and writes UTF-8, as the app
    decodes it (a Windows pipe gets the ANSI code page otherwise)."""
    import importlib
    import io
    import sys

    from arcane_server.desktop import launcher

    seen = []
    mod = importlib.import_module(module)
    monkeypatch.setattr(mod, "main", lambda: seen.append((sys.stdout.line_buffering, sys.stdout.encoding)))
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(io.BytesIO(), encoding="cp1252"))
    monkeypatch.setattr(sys, "argv", ["arcane-server"])
    assert launcher._child([role]) == 0
    assert seen == [(True, "utf-8")]


def test_time_zones_without_a_system_database():
    """Windows has no IANA time zone database: zoneinfo then reads the tzdata package (a dependency). The server
    needs it at import (clock.DEFAULT_EPOCH) and for each player's day; without it the app did not start."""
    import zoneinfo
    from datetime import datetime, timedelta

    zoneinfo.reset_tzpath(to=[])
    try:
        pacific = zoneinfo.ZoneInfo.no_cache("America/Los_Angeles")
        assert pacific.utcoffset(datetime(2023, 12, 1)) == timedelta(hours=-8)
    finally:
        zoneinfo.reset_tzpath()
