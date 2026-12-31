"""The desktop app's entry point (packaging/arcane-play.spec builds it into one program per platform).

    arcane-play [--port 18080] [--no-browser] [--web-client DIR] [--console]
    arcane-play serve-game | serve-battle      the two servers (the app starts them as its own children)
    arcane-play import-client SRC              python -m arcane_server import-client, with the bundled flatc
    arcane-play --self-check                   checks the bundle's parts run (the release workflow's smoke test)

The first run, while the battle host or the content set is missing, serves the setup page (setup_page.py) on the
game's port and opens it in the browser; once the player's files are in, and on every later run, it starts the game
server and the battle server (local.py) and opens http://localhost:<port>/play/. Everything lives in the user's app
data folder (paths.py). The friends page (friends_page.py, on the port after the servers') lets other devices in; with
that on, the app opens it instead of the game. Ctrl-C, closing the console window, or Quit in the macOS window stops both servers; they
also stop on their own if the app goes away (parent_watch.py).

Nothing here imports the server's settings before the app data folder is in the environment (config.py reads it at
import).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import socket
import sys
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from arcane_server.desktop.names import APP_NAME, DISPLAY_NAME, play_url
from arcane_server.desktop.paths import Home, default_home

DEFAULT_PORT = 18080
FROZEN = getattr(sys, "frozen", False)


def bundled(name: str) -> Path | None:
    """A file the app carries next to its code (the browser client, flatc), when frozen."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) / name if FROZEN and meipass else None


def flatc_command() -> str:
    exe = bundled("flatc.exe" if os.name == "nt" else "flatc")
    return str(exe) if exe and exe.is_file() else "flatc"


def port_free(port: int) -> bool:
    """Whether the servers can listen on `port`: bound as they bind it (aiohttp, through asyncio's create_server, sets
    SO_REUSEADDR on POSIX). Without it, the connections a game closed seconds ago (TIME_WAIT: a minute on Linux) made the
    port look taken, and reopening the game right after Ctrl-C only said it was running already. A port something
    listens on stays taken either way; Windows binds without the option, as asyncio does there (it would allow taking
    a port in use)."""
    with socket.socket() as s:
        if os.name == "posix":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def ports_free(port: int) -> bool:
    return port_free(port) and port_free(port + 1)


class Tee(io.TextIOBase):
    """Console (or window) output, also appended to the log file in the app data folder."""

    def __init__(self, *outs: TextIO) -> None:
        self.outs = outs

    def write(self, s: str) -> int:
        for o in self.outs:
            try:
                o.write(s)
                o.flush()
            except (OSError, ValueError):
                pass
        return len(s)


@dataclass
class Links:
    """The pages the app offers, for the window's buttons."""

    port: int
    friends: str = ""  # the friends page, once it is up

    @property
    def play(self) -> str:
        return play_url(self.port)


def content_dir(home: Home) -> Path:
    from arcane_server.config import DEFAULT_CLIENT

    return home.data_dir / "content" / DEFAULT_CLIENT


def needs_setup(home: Home) -> tuple[bool, bool]:
    """Whether the player's APK and content set are still missing."""
    from arcane_server import client_import
    from arcane_server.battle_host import host as bh

    return (bool(bh.BattleHost(bh.DEFAULT_ROOT).missing_files()),
            not (content_dir(home) / client_import.MARKER).is_file())


async def run(args: argparse.Namespace, home: Home, stop: asyncio.Event, out: TextIO,
              open_url: Callable[[str], None], links: Links) -> int:
    """Set up when needed, then run both servers until `stop` is set or one exits."""
    from arcane_server import client_import, local
    from arcane_server.battle_host import host as bh
    from arcane_server.desktop.friends_page import Friends, FriendsServer
    from arcane_server.desktop.setup_page import Jobs, Needs, SetupServer

    def say(text: str) -> None:
        out.write(f"{'app':>6} | {text}\n")

    port, play = args.port, links.play
    if not ports_free(port):
        say(f"port {port} or {port + 1} is in use: {DISPLAY_NAME} is probably running already; opening {play}")
        open_url(play)
        return 0
    web_client = args.web_client or bundled("web_client")
    if web_client is None:
        say("no browser client: give --web-client <its build folder>")
        return 1
    needs = Needs(*needs_setup(home))
    from_setup = False
    if needs.apk or needs.content:
        def install_engine(apk: Path) -> list[str]:
            try:
                bh.setup(apk, bh.DEFAULT_ROOT, log=say)
            except bh.SetupError as e:
                return [str(e)]
            return []

        def import_content(src: Path) -> list[str]:
            result = client_import.import_client(src, home.data_dir, flatc=flatc_command())
            if result.served_in_english:
                say(f"served in English: {', '.join(result.served_in_english)}")
            return result.problems

        setup = SetupServer(home.upload_dir, needs, Jobs(install_engine, import_content), port)
        await setup.start()
        url = f"http://localhost:{port}/setup/"
        say(f"first run: set up in your browser at {url}")
        open_url(url)
        done, stopping = asyncio.create_task(setup.done.wait()), asyncio.create_task(stop.wait())
        await asyncio.wait([done, stopping], return_when=asyncio.FIRST_COMPLETED)
        for t in (done, stopping):
            t.cancel()
        await setup.close()
        if not setup.done.is_set():
            return 0
        from_setup = True  # the setup page moves on to the game by itself
    found = local.checks(web_client=web_client, content_dir=content_dir(home), var_dir=home.var_dir,
                         run=sys.argv[0] if FROZEN else "uv run")
    if not all(c.ok for c in found):
        out.write(local.report(found) + "\n")
        return 1
    friends = Friends(home.settings_file, os.environ)
    page = FriendsServer(friends, port)
    links.friends = await page.start(port + 2)
    say(f"play with friends: {links.friends}")
    opened = from_setup or args.no_browser
    stopping = asyncio.create_task(stop.wait())
    try:
        while True:  # once more each time the player lets friends in or closes the game to them
            friends.changed.clear()
            env = local.server_env({**os.environ, **friends.server_settings()}, port=port, web_client=web_client,
                                   secret=local.battle_secret())
            announce = local.url_announcer(port, out)
            up: set[str] = set()

            def on_line(name: str, line: str) -> None:
                nonlocal opened
                announce(name, line)
                if local.READY_MARK not in line:
                    return
                up.add(name)
                if name == "game" and not opened:
                    opened = True
                    open_url(links.friends if friends.on else play)
                friends.ready = up == {"game", "battle"} and not friends.changed.is_set()

            end = asyncio.Event()
            servers = asyncio.create_task(local.supervise(local.servers(), env, end, out=out, on_line=on_line))
            changed = asyncio.create_task(friends.changed.wait())
            await asyncio.wait([servers, stopping, changed], return_when=asyncio.FIRST_COMPLETED)
            changed.cancel()
            end.set()
            again = friends.changed.is_set() and not stop.is_set() and not servers.done()
            code = await servers
            if not again:
                return code
            say("restarting the servers: " + ("friends can join" if friends.on else "this computer only"))
    finally:
        stopping.cancel()
        await page.close()


def _console(args: argparse.Namespace, home: Home, out: TextIO) -> int:
    from arcane_server import local

    async def main() -> int:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in local.STOP_SIGNALS:
            if os.name == "nt":
                import signal

                signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
            else:
                loop.add_signal_handler(sig, stop.set)
        return await run(args, home, stop, out, _opener(args), Links(args.port))

    return asyncio.run(main())


def _opener(args: argparse.Namespace) -> Callable[[str], None]:
    return (lambda url: None) if args.no_browser else (lambda url: webbrowser.open(url))


def self_check(out: TextIO = sys.stdout) -> int:
    """The bundle is whole: the browser client, the battle engine helper, flatc and the JavaScript engine run, the
    servers' code imports."""
    import subprocess

    from arcane_server.battle_host import host as bh

    problems = []
    web = bundled("web_client")
    if web is None or not (web / "index.html").is_file():
        problems.append(f"no browser client at {web}")
    helper = bh.bundled_helper()
    r = subprocess.run([str(helper)], capture_output=True, text=True, encoding="utf-8") if helper and helper.is_file() else None
    if r is None or r.returncode != 64 or "usage: cas_jit" not in r.stderr:
        problems.append(f"the battle engine helper {helper} does not run")
    r = subprocess.run([flatc_command(), "--version"], capture_output=True, text=True, encoding="utf-8")
    if "23.5.26" not in r.stdout:
        problems.append(f"flatc does not run: {r.stdout or r.stderr}")
    import arcane_server.app  # noqa: F401
    import arcane_server.battle_server.server  # noqa: F401

    for p in problems:
        out.write(f"self-check: {p}\n")
    out.write("self-check: ok\n" if not problems else "")
    return 1 if problems else 0


def _child(argv: list[str]) -> int:
    """The app started as one of its own servers, or a server command line."""
    role, rest = argv[0], argv[1:]
    # line by line to the app, which reads each server's output as it comes (the frozen interpreter does not take
    # PYTHONUNBUFFERED nor PYTHONIOENCODING from the environment): the "Running on" line is how it knows the game is
    # up; in UTF-8, as the app decodes it (Windows would write the ANSI code page)
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(line_buffering=True, encoding="utf-8")
    if role == "serve-game":
        from arcane_server.__main__ import main as game_main

        sys.argv = [sys.argv[0], *rest]
        game_main()
        return 0
    if role == "serve-battle":
        from arcane_server.battle_server.__main__ import main as battle_main

        sys.argv = [sys.argv[0], *rest]
        battle_main()
        return 0
    from arcane_server import client_import  # import-client

    if not any(a == "--flatc" or a.startswith("--flatc=") for a in rest):
        rest = [*rest, "--flatc", flatc_command()]
    return client_import.main(["import-client", *rest])


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    home = Home(default_home())
    for key, value in home.environ().items():
        os.environ.setdefault(key, value)
    if argv[:1] and argv[0] in ("serve-game", "serve-battle", "import-client"):
        return _child(argv)
    if argv == ["--self-check"]:
        return self_check()
    ap = argparse.ArgumentParser(prog=APP_NAME, description="Play in your browser: runs the game server, its "
                                 "battle server and the browser client on this computer.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT,
                    help=f"the game's port; the battle server and the friends page take the next two (default {DEFAULT_PORT})")
    ap.add_argument("--no-browser", action="store_true", help="do not open the browser")
    ap.add_argument("--web-client", type=Path, help="the browser client's build folder (default: the bundled one)")
    ap.add_argument("--console", action="store_true", help="macOS: run in the terminal instead of a window")
    args = ap.parse_args(argv)
    if not 1 <= args.port <= 65533:
        ap.error("--port must be 1..65533 (the battle server and the friends page take the next two)")
    home.var_dir.mkdir(parents=True, exist_ok=True)
    with home.log_file.open("a", encoding="utf-8") as log_file:
        if sys.platform == "darwin" and FROZEN and not args.console:
            from arcane_server.desktop.window import run_window

            links = Links(args.port)
            return run_window(lambda stop, out: run(args, home, stop, Tee(out, log_file), _opener(args), links),
                              links, home)
        return _console(args, home, Tee(sys.stdout, log_file))


if __name__ == "__main__":
    sys.exit(main())
