"""The desktop app's first-run setup: a page in the player's browser that takes their APK and content set.

The page (setup.html) uploads what is missing to this local server, which stores it under the app's upload folder:

    POST /setup/begin            {"apk": bytes, "content": bytes}: clears the upload folder, checks the free space
    PUT  /setup/upload/apk                 the APK
    PUT  /setup/upload/content.zip         the content set as a zip, or
    PUT  /setup/upload/content/<path>      each file of the content set's folder (the folder's own name first)
    POST /setup/run              {"content": "zip" | "folder" | null}: sets up the battle host from the APK and
                                 imports the content set, in the background
    GET  /setup/state            what is still needed, the step running, its error

Then `done` is set and the launcher starts the game servers on the same port; the page waits for /play/ and opens
it. Only this computer's browser can use it: the server listens on the loopback address, answers only requests whose
Host is this server (no DNS rebinding) and refuses writes whose Origin is another site.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from aiohttp import web

from arcane_server.downloads import DownloadError, ensure_free_space

log = logging.getLogger(__name__)
PAGE = Path(__file__).with_name("setup.html")
DONE_GRACE = 5.0  # seconds the setup server waits, once done, for the page to read that
CHUNK = 1 << 20
SPACE_FACTOR = 2.2  # a content set needs about twice its size while it is imported (upload + the imported set)
LOOPBACK_NAMES = ("localhost", "127.0.0.1", "[::1]")


@dataclass
class Needs:
    apk: bool
    content: bool


@dataclass
class State:
    needs: Needs
    step: str = "waiting"  # waiting | battle host | content set | done | error
    message: str = ""
    problems: list[str] = field(default_factory=list)

    def json(self) -> dict:
        return {"needs": {"apk": self.needs.apk, "content": self.needs.content}, "step": self.step,
                "message": self.message, "problems": self.problems[:30]}


@dataclass(frozen=True)
class Jobs:
    """What a run does, given the uploaded files (blocking: run in a thread). Each returns its problems."""

    install_engine: Callable[[Path], list[str]]
    import_content: Callable[[Path], list[str]]


def safe_relative(path: str) -> PurePosixPath | None:
    """An uploaded file's path inside the upload folder, or None when it would leave it."""
    p = PurePosixPath(path.replace("\\", "/"))
    if not p.parts or p.is_absolute() or any(part in ("", ".", "..") or ":" in part for part in p.parts):
        return None
    return p


class SetupServer:
    def __init__(self, upload_dir: Path, needs: Needs, jobs: Jobs, port: int) -> None:
        self.upload_dir = upload_dir
        self.state = State(needs)
        self.jobs = jobs
        self.port = port
        self.done = asyncio.Event()
        self.done_seen = asyncio.Event()  # the page has read the "done" state
        self._task: asyncio.Task | None = None
        self.app = web.Application(middlewares=[self._only_this_computer], client_max_size=0)
        r = self.app.router
        r.add_get("/", self._to_setup)
        r.add_get("/play/{tail:.*}", self._to_setup)
        r.add_get("/setup/", self._page)
        r.add_get("/setup/state", self._state)
        r.add_post("/setup/begin", self._begin)
        r.add_put("/setup/upload/apk", self._upload_apk)
        r.add_put("/setup/upload/content.zip", self._upload_zip)
        r.add_put("/setup/upload/content/{path:.+}", self._upload_file)
        r.add_post("/setup/run", self._run)
        self._runner: web.AppRunner | None = None

    # --- serving -------------------------------------------------------------------------------------------------

    async def start(self, host: str = "127.0.0.1") -> None:
        self._runner = web.AppRunner(self.app, access_log=None)
        await self._runner.setup()
        await web.TCPSite(self._runner, host, self.port).start()

    async def close(self) -> None:
        if self._task:
            await asyncio.gather(self._task, return_exceptions=True)
        if self.done.is_set():
            # the page polls the state each second: it learns that the setup is done before this server goes (its next
            # request would fail, and it showed that as an error while the game servers started)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.done_seen.wait(), DONE_GRACE)
        if self._runner:
            await self._runner.cleanup()

    @web.middleware
    async def _only_this_computer(self, request: web.Request, handler):
        allowed = {f"{name}:{self.port}" for name in LOOPBACK_NAMES}
        if request.host not in allowed:
            raise web.HTTPForbidden(text="open this page as http://localhost:%d/setup/" % self.port)
        origin = request.headers.get("Origin")
        if request.method != "GET" and origin is not None and origin.removeprefix("http://") not in allowed:
            raise web.HTTPForbidden(text="cross-site request refused")
        return await handler(request)

    # --- handlers ------------------------------------------------------------------------------------------------

    async def _to_setup(self, request: web.Request) -> web.Response:
        raise web.HTTPFound("/setup/")

    async def _page(self, request: web.Request) -> web.Response:
        return web.Response(body=PAGE.read_bytes(), content_type="text/html", headers={"Cache-Control": "no-store"})

    async def _state(self, request: web.Request) -> web.Response:
        if self.state.step == "done":
            self.done_seen.set()
        return web.json_response(self.state.json(), headers={"Cache-Control": "no-store"})

    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

    async def _begin(self, request: web.Request) -> web.Response:
        if self._busy():
            raise web.HTTPConflict(text="setup is running")
        sizes = await request.json()
        shutil.rmtree(self.upload_dir, ignore_errors=True)
        self.upload_dir.mkdir(parents=True)
        need = int(sizes.get("apk") or 0) + int(SPACE_FACTOR * int(sizes.get("content") or 0))
        try:
            ensure_free_space(self.upload_dir, need, "the setup")
        except DownloadError as e:
            return web.json_response({"error": str(e)}, status=507)
        self.state.step, self.state.message, self.state.problems = "waiting", "", []
        return web.json_response({"ok": True})

    async def _receive(self, request: web.Request, dest: Path) -> web.Response:
        if self._busy():
            raise web.HTTPConflict(text="setup is running")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        with tmp.open("wb") as f:
            async for chunk in request.content.iter_chunked(CHUNK):
                f.write(chunk)
        tmp.replace(dest)
        return web.json_response({"ok": True})

    async def _upload_apk(self, request: web.Request) -> web.Response:
        return await self._receive(request, self.upload_dir / "game.apk")

    async def _upload_zip(self, request: web.Request) -> web.Response:
        return await self._receive(request, self.upload_dir / "content.zip")

    async def _upload_file(self, request: web.Request) -> web.Response:
        rel = safe_relative(request.match_info["path"])
        if rel is None:
            raise web.HTTPBadRequest(text="bad file path")
        return await self._receive(request, self.upload_dir / "content" / Path(*rel.parts))

    async def _run(self, request: web.Request) -> web.Response:
        if self._busy():
            raise web.HTTPConflict(text="setup is running")
        content = (await request.json()).get("content")
        apk = self.upload_dir / "game.apk"
        source = {"zip": self.upload_dir / "content.zip", "folder": self.upload_dir / "content"}.get(content)
        missing = [what for what, needed, path in (("the APK", self.state.needs.apk, apk),
                                                   ("the content set", self.state.needs.content, source))
                   if needed and (path is None or not path.exists())]
        if missing:
            return web.json_response({"error": f"upload {' and '.join(missing)} first"}, status=400)
        self._task = asyncio.create_task(self._setup(apk if self.state.needs.apk else None,
                                                     source if self.state.needs.content else None))
        return web.json_response({"ok": True})

    async def _setup(self, apk: Path | None, content: Path | None) -> None:
        s = self.state
        steps = [("battle host", "Setting up the battle engine from the APK", self.jobs.install_engine, apk),
                 ("content set", "Checking and importing the content set (a minute or two)",
                  self.jobs.import_content, content)]
        for step, message, job, source in steps:
            if source is None:
                continue
            s.step, s.message, s.problems = step, message, []
            try:
                problems = await asyncio.to_thread(job, source)
            except Exception as e:  # noqa: BLE001 - shown on the page, the player can retry
                log.exception("setup: %s failed", step)
                problems = [f"{type(e).__name__}: {e}"]
            if problems:
                s.step, s.message, s.problems = "error", f"The {step} could not be set up", problems
                return
            if step == "battle host":
                s.needs.apk = False
            else:
                s.needs.content = False
        shutil.rmtree(self.upload_dir, ignore_errors=True)
        s.step, s.message = "done", "Starting the game"
        self.done.set()
