"""A content set read from a zip (bundle_store.py, Settings.content_zip): the offline APK that carries the set."""

import dataclasses
import json
import types
import zipfile

import pytest
from aiohttp import web

from arcane_server import app as server_app
from arcane_server import bundle_store, web_content
from arcane_server.bundle_crc import unity_crc_of
from arcane_server.config import settings_problems
from arcane_server.content import ContentError
from arcane_server.proto import serverproto_pb2 as pb

from test_content import SMALL, _load, small_set  # noqa: F401  (small_set: the fixture)

ROOT = "assets/arcane_content/"


def make_zip(settings, path, *, compress_bundles=False, pad=4096, bundles=""):
    """`settings`' content folder as a content zip under ROOT, after a stored padding entry (bundle data at offsets
    other than 0 and not aligned by accident), bundles stored (in the set's assets/, or under `bundles`), the other
    files deflated: the APK's layout."""
    cdir = settings.content_dir
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("classes.dex"), b"\0" * pad, compress_type=zipfile.ZIP_STORED)
        for f in sorted(p for p in cdir.rglob("*") if p.is_file()):
            rel = f.relative_to(cdir).as_posix()
            stored = rel.startswith("assets/") and not compress_bundles
            name = f"{ROOT}content/{settings.client}/{rel}"
            if bundles and rel.startswith("assets/"):
                name = bundles + rel.removeprefix("assets/")
            z.write(f, name, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
    return path


@pytest.fixture
def zip_set(small_set, tmp_path):  # noqa: F811
    """small_set moved into a content zip; the content folder is a new, empty one."""
    settings, rel = small_set
    original = settings.content_dir
    z = make_zip(settings, tmp_path / "game.apk")
    work = tmp_path / "work"
    zipped = dataclasses.replace(settings, data_dir=work, content_zip=z, content_zip_root=ROOT)
    return zipped, rel, original


@pytest.mark.requires_client_data
def test_zip_set_loads_without_copying_bundles(zip_set, monkeypatch):
    settings, rel, original = zip_set
    c = _load(settings, rel, monkeypatch)
    assert set(c.bundle_sizes) == set(SMALL)
    assert c.problems() == []
    assert not (settings.content_dir / "assets").exists()  # the bundles stay in the zip
    for name in ("asset_bundle_metadata.json", "gamedata/gamedata-static.json", "localization/Loc_English.txt"):
        assert (settings.content_dir / name).read_bytes() == (original / name).read_bytes()
    for name in SMALL:
        assert c.bundle_bytes(name) == (original / "assets" / name).read_bytes()
        path, off, length = c.bundle_span(name)
        assert path == settings.content_zip and off > 4096 and length == (original / "assets" / name).stat().st_size
    assert c.bundle_span("not_in_the_list") is None and c.bundle_bytes("not_in_the_list") is None
    # the CRC cache sits in the content folder, keyed by the zip entry (not the zip's path: an update moves the APK)
    cache = json.loads((settings.content_dir / bundle_store.CRC_CACHE).read_text(encoding="utf-8"))
    assert set(cache) == set(SMALL) and all(":zip-crc32:" in v[0] for v in cache.values())
    assert str(settings.content_zip) not in json.dumps(cache)


@pytest.mark.requires_client_data
def test_bundles_elsewhere_in_the_zip(zip_set, monkeypatch, tmp_path):
    """The offline APK keeps the bundles where the client loads the bundles shipped with the app (assets/bundles/), the
    rest of the set under ROOT (ARCANE_CONTENT_ZIP_BUNDLES)."""
    settings, rel, original = zip_set
    z = make_zip(settings_with(settings, original), tmp_path / "apk.apk", bundles="assets/bundles/")
    with zipfile.ZipFile(z) as zz:
        assert not [n for n in zz.namelist() if n.startswith(f"{ROOT}content/t/assets/")]
    apk = dataclasses.replace(settings, content_zip=z, content_zip_bundles="assets/bundles/")
    assert not any("ARCANE_CONTENT_ZIP" in p for p in settings_problems(apk))
    c = _load(apk, rel, monkeypatch)
    assert c.problems() == [] and set(c.bundle_sizes) == set(SMALL)
    for name in SMALL:
        assert c.bundle_bytes(name) == (original / "assets" / name).read_bytes()
    assert not (apk.content_dir / "assets").exists()
    with pytest.raises(ContentError, match="bundles missing"):  # the default place has none
        _load(dataclasses.replace(apk, content_zip_bundles=""), rel, monkeypatch)


@pytest.mark.requires_client_data
@pytest.mark.parametrize("zipped", [True, False])
def test_bundles_the_build_changed_are_checked_and_listed_by_their_own_rows(small_set, monkeypatch, tmp_path, zipped):  # noqa: F811
    """arcane-patcher puts changed screens in place of the set's bundles and names them in changed_bundles.json."""
    settings, rel = small_set
    changed, other = SMALL[0], SMALL[1]
    folder = settings.content_dir
    data = (folder / "assets" / other).read_bytes()  # a readable bundle of another size and CRC
    (folder / "assets" / changed).write_bytes(data)
    with pytest.raises(ContentError, match="differ in size"):
        _load(settings, rel, monkeypatch)
    row = {"bundleName": changed, "crc": unity_crc_of(data, other), "downloadSizeByte": len(data)}
    listing = folder / "changed_bundles.json"
    listing.write_text(json.dumps({"bundles": [row, {**row, "bundleName": "not_in_the_list"}]}), encoding="utf-8")
    if zipped:
        z = make_zip(settings, tmp_path / "apk.apk", bundles="assets/bundles/")
        settings = dataclasses.replace(settings, data_dir=tmp_path / "work", content_zip=z, content_zip_root=ROOT,
                                       content_zip_bundles="assets/bundles/")
    c = _load(settings, rel, monkeypatch)
    served = {b.bundle_name: (b.download_size_byte, b.crc) for b in pb.AssetBundleMetadata.FromString(c.asset_metadata).bundle_info}
    assert set(served) == set(SMALL) and served[changed] == (len(data), row["crc"])
    assert c.bundle_bytes(changed) == data
    if zipped:  # the next build changed nothing: what the last one unpacked does not count
        (folder / "changed_bundles.json").unlink()
        z = make_zip(dataclasses.replace(settings, data_dir=folder.parents[1]), tmp_path / "next.apk", bundles="assets/bundles/")
        with pytest.raises(ContentError, match="differ in size"):
            _load(dataclasses.replace(settings, content_zip=z), rel, monkeypatch)


@pytest.mark.requires_client_data
def test_rest_is_unpacked_once(zip_set):
    settings, _, _ = zip_set
    prefix = bundle_store.set_prefix(ROOT, settings.client)
    first = bundle_store.unpack_rest(settings.content_zip, prefix, settings.content_dir)
    assert "gamedata/gamedata-static.json" in first and not any(p.startswith("assets/") for p in first)
    assert bundle_store.unpack_rest(settings.content_zip, prefix, settings.content_dir) == []
    loc = settings.content_dir / "localization" / "Loc_English.txt"
    loc.write_text("X|y\n", encoding="utf-8")  # changed on disk: unpacked again from the zip
    assert bundle_store.unpack_rest(settings.content_zip, prefix, settings.content_dir) == ["localization/Loc_English.txt"]


@pytest.mark.requires_client_data
def test_a_new_zip_is_read_again(zip_set, monkeypatch, tmp_path):
    """An app update installs the APK elsewhere with other bytes: the new zip's files replace the unpacked ones."""
    settings, rel, original = zip_set
    _load(settings, rel, monkeypatch)
    (original / "localization" / "Loc_French.txt").write_text("A|b\n", encoding="utf-8")
    moved = dataclasses.replace(settings, content_zip=make_zip(settings_with(settings, original), tmp_path / "new.apk"))
    _load(moved, rel, monkeypatch)
    assert (settings.content_dir / "localization" / "Loc_French.txt").read_text(encoding="utf-8") == "A|b\n"


def settings_with(settings, content_dir):
    return dataclasses.replace(settings, data_dir=content_dir.parent.parent)


@pytest.mark.requires_client_data
def test_compressed_bundles_are_refused(zip_set, monkeypatch, tmp_path):
    settings, rel, original = zip_set
    bad = dataclasses.replace(settings, content_zip=make_zip(settings_with(settings, original), tmp_path / "c.apk",
                                                             compress_bundles=True))
    with pytest.raises(ContentError, match="bundles must be stored"):
        _load(bad, rel, monkeypatch)


@pytest.mark.requires_client_data
def test_a_zip_missing_a_bundle_is_refused(zip_set, monkeypatch, tmp_path):
    settings, rel, original = zip_set
    (original / "assets" / "audio_ui").unlink()
    bad = dataclasses.replace(settings, content_zip=make_zip(settings_with(settings, original), tmp_path / "m.apk"))
    with pytest.raises(ContentError, match="1 bundles missing"):
        _load(bad, rel, monkeypatch)


@pytest.mark.requires_client_data
def test_settings_problems(zip_set, tmp_path):
    settings, _, _ = zip_set
    assert not any("ARCANE_CONTENT_ZIP" in p for p in settings_problems(settings))
    for changed, expect in (
        (dict(content_zip=tmp_path / "nope.apk"), "no such file"),
        (dict(content_zip_root="assets/arcane_content"), "must end with '/'"),
        (dict(content_zip_bundles="assets/bundles"), "ARCANE_CONTENT_ZIP_BUNDLES='assets/bundles' must end with '/'"),
        (dict(content_zip_root="other/"), "holds no content set other/content/"),
        (dict(content_zip=None), "are set without ARCANE_CONTENT_ZIP"),
    ):
        assert any(expect in p for p in settings_problems(dataclasses.replace(settings, **changed))), changed
    (tmp_path / "text.apk").write_text("not a zip", encoding="utf-8")
    assert any("not a zip file" in p for p in settings_problems(dataclasses.replace(settings, content_zip=tmp_path / "text.apk")))


class _Matchmaking:
    def __init__(self):
        self.events = []

    def download_started(self, remote):
        self.events.append("started")

    def download_finished(self, remote):
        self.events.append("finished")


@pytest.mark.requires_client_data
async def test_bundles_are_downloaded_from_the_zip(zip_set, monkeypatch, aiohttp_client):
    """The CDN route and the desktop browser's route send each bundle's bytes from its place in the zip (the full
    server needs the whole set: its content checks look for bundles small_set does not have, so the routes run on
    their own here)."""
    settings, rel, original = zip_set
    content = _load(settings, rel, monkeypatch)
    game = types.SimpleNamespace(content=content, matchmaking=_Matchmaking())
    app = web.Application()
    app[server_app.GAME] = game
    app[server_app.SETTINGS] = settings
    app[web_content.GAME] = game
    app.router.add_get("/assets/{version}/{name}", server_app.cdn_asset)
    app.router.add_get(web_content.INDEX_PATH + "/{path:.+}", web_content.http_file)
    http = await aiohttp_client(app)
    for name in SMALL:
        want = (original / "assets" / name).read_bytes()
        r = await http.get(f"/assets/{content.bundle_version}-Android/{name}")
        assert r.status == 200 and r.content_length == len(want) and await r.read() == want
        r = await http.get(f"/web/content/assets/{name}")
        assert r.status == 200 and await r.read() == want
    assert game.matchmaking.events == ["started", "finished"] * len(SMALL)  # PvP starts wait for downloads
    assert (await http.get(f"/assets/{content.bundle_version}-Android/not_in_the_list")).status == 404
    assert (await http.get("/web/content/assets/not_in_the_list")).status == 404
