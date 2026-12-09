"""The News page never waits for art (news.py, news_art.py): the page lays every image out from its family's shape
right away, the art route extracts one image when asked, and the server extracts the rest in the background after
startup (news.warm_art). The cache sits beside the database, which the phone keeps across server updates."""

from __future__ import annotations

import asyncio
import builtins
import dataclasses
import re
import threading
from pathlib import Path

import pytest

from arcane_server import clock, news, news_art, schedule
from arcane_server.app import GAME, create_app
from arcane_server.config import PROJECT_ROOT, Settings

GUARD_S = 30  # a hang guard only: the page answers without extracting, an old page waited for every image


@pytest.fixture(params=["unitypy", "pure"])
def extractor(request, monkeypatch):
    """Both extraction paths: UnityPy/Pillow (hosted, when installed) and the pure-Python fallback (the phone)."""
    if request.param == "unitypy":
        if not news_art._unitypy_available():
            pytest.skip("UnityPy not installed")
        return "unitypy"
    real_import = builtins.__import__

    def no_unitypy_or_pil(name, *args, **kwargs):
        if name.split(".")[0] in ("UnityPy", "PIL"):
            raise ImportError(f"blocked in phone simulation: {name}")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_unitypy_or_pil)
    assert news_art.extractor_available()
    return "pure"


@pytest.fixture
def gate(monkeypatch):
    """Extraction blocked until the test opens the gate (an Event, never a sleep); every call is recorded."""
    opened, calls = threading.Event(), []
    real = news_art.extract

    def blocked(bundle, texture, aspect):
        calls.append(texture)
        opened.wait(GUARD_S)
        return real(bundle, texture, aspect)

    monkeypatch.setattr(news_art, "extract", blocked)
    monkeypatch.setattr(news_art, "_MISSING", set())
    yield opened, calls
    opened.set()  # never leave the art thread waiting


def imgs(html: str) -> list[tuple[str, int, int]]:
    return [(src, int(w), int(h)) for src, w, h in
            re.findall(r'<img [^>]*src="([^"]+)" width="(\d+)" height="(\d+)"', html)]


async def test_first_view_answers_without_waiting_for_art(client, extractor, gate):
    """A fresh cache (each test's database folder) and extraction blocked: the first view answers at once and lays
    out every image the schedules show at its family's shape, its <img> pointing at the art route. The same page
    once the files exist has the same images and sizes (no layout depends on the file)."""
    opened, calls = gate
    g = client.http.app[GAME]
    assert not news_art.art_dir(g.settings).exists()
    r = await asyncio.wait_for(client.http.get("/news/english"), GUARD_S)
    html = await r.text()
    assert r.status == 200 and calls == []  # nothing extracted for the page
    shown = imgs(html)
    expected = {i for i in news.page_images(g, clock.now()) if news_art.available(g, i)}
    assert len(expected) >= 10
    assert {src for src, _, _ in shown} == {f"{news.ART_PATH}/{i}.webp" for i in expected}
    for src, w, h in shown:
        image_id = src.removeprefix(news.ART_PATH + "/").removesuffix(".webp")
        aspect = news_art.FAMILIES[news_art.family(image_id)].aspect
        assert (w, h) == news_art.layout_size(image_id)
        assert abs(w / aspect - h) <= 1 and w <= news_art.MAX_WIDTH and h <= news_art.MAX_HEIGHT
    assert 'onerror="this.remove()"' in html  # an image that cannot be extracted leaves no empty box

    opened.set()  # the art route extracts on request, off the event loop
    src = shown[0][0]
    resp = await client.http.get(src)
    body = await resp.read()
    assert resp.status == 200 and calls
    w, h = news_art.image_size(body[:30])
    assert abs(w / h - shown[0][1] / shown[0][2]) < 0.02
    assert resp.headers["Content-Type"] == ("image/webp" if extractor == "unitypy" else "image/png")
    after = imgs(await (await client.http.get("/news/english")).text())
    assert sorted(after) == sorted(shown)


async def test_art_route_extracts_on_demand(client, extractor):
    g = client.http.app[GAME]
    image_id = "raids_ursula/raid_banner"
    p = news_art.path_of(g.settings, image_id)
    assert not p.exists()
    resp = await client.http.get(f"{news.ART_PATH}/{image_id}.webp")
    body = await resp.read()
    assert resp.status == 200 and p.read_bytes() == body
    w, h = news_art.image_size(body[:30])
    assert abs(w / news_art.FAMILIES["raid_select"].aspect - h) <= 1


@pytest.fixture
async def warming_server(aiohttp_client, settings, monkeypatch):
    """A server that warms the art cache after startup, with a fast fake extractor (the real one is covered above)
    and every_image's range cut to a month after the current horizon (the whole range is ~450 images)."""
    order: list[str] = []

    def fake_extract(bundle, texture, aspect):
        order.append(texture)
        return news_art._encode_png(2, 1, b"\0" + b"\0\0\0" * 2, has_alpha=False)

    monkeypatch.setattr(news_art, "extract", fake_extract)
    monkeypatch.setattr(news_art, "_MISSING", set())
    horizon_end = schedule.horizon_end(clock.now())
    window = (horizon_end, horizon_end + 30 * 86400)  # every_image's range cut to a month after the horizon
    monkeypatch.setattr(news, "image_windows", lambda: [window])
    extra: set[str] = set()
    s = dataclasses.replace(settings, news_art_warm=True)
    srv = await aiohttp_client(create_app(s))
    g = srv.app[GAME]
    extra.update(i for i in news.all_images(g, *window) - news.page_images(g, clock.now()) if news_art.available(g, i))
    return srv, order, extra


async def test_background_warmer_fills_the_cache_current_images_first(warming_server, monkeypatch):
    srv, order, extra = warming_server
    g = srv.app[GAME]
    await asyncio.wait_for(asyncio.shield(srv.app[news.ART_WARMER]), GUARD_S)
    horizon = {i for i in news.page_images(g, clock.now()) if news_art.available(g, i)}
    assert extra and len(order) == len(horizon) + len(extra)
    assert set(order[:len(horizon)]) == {i.split("/")[1] for i in horizon}  # what the page shows now comes first
    assert all(news_art.path_of(g.settings, i).is_file() for i in horizon | extra)
    assert news_art.warmed(g.settings, news.warm_key(g.settings))
    order.clear()  # the next start finds it done and does nothing
    await news.warm_art(g, asyncio.sleep(0))
    assert order == []


async def test_warmer_skips_without_client_files_or_extractor(client, monkeypatch):
    g = client.http.app[GAME]
    calls = []
    monkeypatch.setattr(news_art, "extract", lambda *a: calls.append(a))
    on = dataclasses.replace(g.settings, news_art_warm=True)
    monkeypatch.setattr(g, "settings", dataclasses.replace(on, toggles=dataclasses.replace(on.toggles, serve_client_files=False)))
    await news.warm_art(g, asyncio.sleep(0))
    monkeypatch.setattr(g, "settings", on)
    monkeypatch.setattr(news_art, "extractor_available", lambda: False)
    await news.warm_art(g, asyncio.sleep(0))
    assert calls == []


def test_art_cache_is_beside_the_database_not_in_the_server_folder(tmp_path):
    """The phone runs a downloaded server release from its own folder per version (…/server/<version>/src) and keeps
    the database in the app's files folder (ARCANE_DB, ARCANE_VAR_DIR unset): the cache must be next to the
    database, or every server update starts it empty. Hosted and desktop servers keep the database in var/."""
    app_files = tmp_path / "files" / "arcane_offline"
    s = Settings(host="127.0.0.1", port=1, public_base_url=None, data_dir=tmp_path / "data",
                 db_path=app_files / "arcane.sqlite3", client="v29", seed_player=None)
    d = news_art.art_dir(s)
    assert d.is_relative_to(app_files / "cache" / "news_art") and not d.is_relative_to(PROJECT_ROOT)
    hosted = dataclasses.replace(s, db_path=PROJECT_ROOT / "var" / "arcane.sqlite3")
    assert news_art.art_dir(hosted).is_relative_to(PROJECT_ROOT / "var" / "cache" / "news_art")
    assert Path(news_art.art_dir(s)).name == f"v{news_art.ART_VERSION}"
