"""tools/battle_host.py setup and arcane_server.battle_host: the engine library from the player's APK, the cas_jit
helper (bundled, local build, or this version's release), the check that the helper loads the engine, and the battle
server's default engine command pointing at it."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

from arcane_server.battle_host import host as bh
from arcane_server.battle_server.engine import EngineCommand
from arcane_server.config import PROJECT_ROOT

sys.path.insert(0, str(PROJECT_ROOT / "tools"))

import battle_host as cli  # noqa: E402

ELF_ARM64 = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + b"\x03\x00\xb7\x00" + b"\0" * 44  # e_machine 183: AArch64
ELF_X86_64 = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + b"\x03\x00\x3e\x00" + b"\0" * 44


def make_apk(path: Path, engine: bytes | None = ELF_ARM64 + b"engine") -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", b"manifest")
        if engine is not None:
            z.writestr("lib/arm64-v8a/libcas-battle.so", engine)
    return path


@pytest.fixture
def no_build(tmp_path, monkeypatch):
    """Neither a bundled helper nor a local build: setup has to install one."""
    monkeypatch.setattr(bh, "local_build", lambda p=None: tmp_path / "no-build" / bh.HELPER)
    monkeypatch.setattr(bh, "bundled_helper", lambda: None)


@pytest.fixture
def checked(monkeypatch):
    """check_engine without running a helper: records the hosts it was asked about."""
    seen = []
    monkeypatch.setattr(bh, "check_engine", lambda host: seen.append(host) or "engine version 1")
    return seen


def test_setup_installs_the_engine_and_the_given_helper(tmp_path, no_build, checked):
    helper = tmp_path / "cas_jit"
    helper.write_bytes(b"helper")
    lines = []
    host = bh.setup(make_apk(tmp_path / "game.apk"), tmp_path / "host", cas_jit=helper, log=lines.append)
    assert host.engine.read_bytes() == ELF_ARM64 + b"engine"
    assert host.helper() == tmp_path / "host" / bh.HELPER and host.helper().read_bytes() == b"helper"
    assert host.engine_argv() == (str(host.helper()), str(host.engine))
    assert checked == [host] and lines == ["battle engine loaded: engine version 1"]
    assert not host.problems()


def test_the_helper_is_the_bundled_one_then_the_local_build_then_the_downloaded_one(tmp_path, monkeypatch):
    host = bh.BattleHost(tmp_path / "host")
    build = tmp_path / "out" / bh.HELPER
    monkeypatch.setattr(bh, "local_build", lambda p=None: build)
    monkeypatch.setattr(bh, "bundled_helper", lambda: None)
    assert host.helper() == host.downloaded_helper
    build.parent.mkdir()
    build.write_bytes(b"x")
    assert host.helper() == build
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / bh.HELPER).write_bytes(b"x")
    monkeypatch.setattr(bh, "bundled_helper", lambda: bundle / bh.HELPER)
    assert host.helper() == bundle / bh.HELPER


def test_bundled_helper_is_next_to_the_frozen_code(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert bh.bundled_helper() == tmp_path / bh.HELPER
    monkeypatch.setattr(sys, "frozen", False)
    assert bh.bundled_helper() is None


def test_setup_without_a_helper_downloads_this_versions_release_build(tmp_path, no_build, checked, monkeypatch):
    fetched = []

    def fetch(asset, dest, log):
        fetched.append(asset)
        dest.write_bytes(b"released helper")

    monkeypatch.setattr(bh, "fetch_release_asset", fetch)
    host = bh.setup(make_apk(tmp_path / "game.apk"), tmp_path / "host", log=lambda _: None)
    assert fetched == [bh.helper_asset()] and host.helper().read_bytes() == b"released helper"
    assert not list((tmp_path / "host").glob("*.download"))


def test_release_helper_names_name_the_platform():
    assert bh.helper_asset("1.2.3", ("Linux", "x86_64")).name == "cas_jit-linux-x64-1.2.3"
    assert bh.helper_asset("1.2.3", ("Linux", "aarch64")).name == "cas_jit-linux-arm64-1.2.3"
    assert bh.helper_asset("1.2.3", ("Darwin", "arm64")).name == "cas_jit-macos-arm64-1.2.3"
    assert bh.helper_asset("1.2.3", ("Darwin", "x86_64")).name == "cas_jit-macos-x64-1.2.3"
    assert bh.helper_asset("1.2.3", ("Windows", "AMD64")).name == "cas_jit-windows-x64-1.2.3.exe"


def test_a_failed_download_says_how_to_build_the_helper(tmp_path, no_build, checked, monkeypatch):
    from arcane_server.downloads import DownloadError

    def fetch(asset, dest, log):
        raise DownloadError("download failed: timed out")

    monkeypatch.setattr(bh, "fetch_release_asset", fetch)
    with pytest.raises(bh.SetupError, match=r"timed out; or build it with `python native/cas_jit/build.py`"):
        bh.setup(make_apk(tmp_path / "game.apk"), tmp_path / "host", log=lambda _: None)


def test_setup_refuses_an_apk_without_an_arm64_engine(tmp_path, checked):
    with pytest.raises(bh.SetupError, match="has no lib/arm64-v8a/libcas-battle.so"):
        bh.setup(make_apk(tmp_path / "x.apk", engine=None), tmp_path / "host")
    with pytest.raises(bh.SetupError, match="not an arm64 library"):
        bh.setup(make_apk(tmp_path / "y.apk", engine=ELF_X86_64), tmp_path / "host")
    (tmp_path / "junk.apk").write_bytes(b"junk")
    with pytest.raises(bh.SetupError, match="not an APK"):
        bh.setup(tmp_path / "junk.apk", tmp_path / "host")
    with pytest.raises(bh.SetupError, match="no such file"):
        bh.setup(tmp_path / "missing.apk", tmp_path / "host")
    with pytest.raises(bh.SetupError, match="no cas_jit helper at"):
        bh.setup(make_apk(tmp_path / "z.apk"), tmp_path / "host", cas_jit=tmp_path / "nope")
    assert checked == []


def test_setup_checks_the_engine_with_the_real_helper(tmp_path, cas_jit, monkeypatch):
    monkeypatch.setattr(bh, "bundled_helper", lambda: None)
    monkeypatch.setattr(bh, "local_build", lambda p=None: cas_jit.helper)
    lines = []
    host = bh.setup(make_apk(tmp_path / "game.apk", cas_jit.test_engine.read_bytes()), tmp_path / "host",
                    log=lines.append)
    assert lines == ["battle engine loaded: engine version 7001"]
    assert host.engine_argv() == (str(cas_jit.helper), str(tmp_path / "host" / "libcas-battle.so"))
    # a library the helper cannot load fails setup with the helper's reason
    with pytest.raises(bh.SetupError, match="cannot load .*unexpected program header size"):
        bh.setup(make_apk(tmp_path / "bad.apk", ELF_ARM64), tmp_path / "h2")


def test_engine_command_default_is_the_battle_host(tmp_path, monkeypatch):
    monkeypatch.setattr(bh, "DEFAULT_ROOT", tmp_path / "host")
    monkeypatch.setattr(bh, "bundled_helper", lambda: None)
    monkeypatch.setattr(bh, "local_build", lambda p=None: tmp_path / "out" / bh.HELPER)
    cmd = EngineCommand.from_setting("")
    assert cmd.argv == (str(tmp_path / "host" / bh.HELPER), str(tmp_path / "host" / "libcas-battle.so"))
    assert any("tools/battle_host.py setup" in p for p in cmd.problems())
    assert EngineCommand.from_setting("/x/y --fixed-time 5 /z").argv == ("/x/y", "--fixed-time", "5", "/z")
    assert EngineCommand(("/definitely/missing",)).problems()


def test_problems_name_the_missing_files(tmp_path, no_build):
    host = bh.BattleHost(tmp_path / "host")
    (problem,) = host.problems()
    assert "libcas-battle.so" in problem and bh.HELPER in problem and "tools/battle_host.py setup" in problem


def test_cli_setup(tmp_path, no_build, checked, capsys):
    helper = tmp_path / "cas_jit"
    helper.write_bytes(b"helper")
    rc = cli.main(["setup", "--apk", str(make_apk(tmp_path / "game.apk")), "--dir", str(tmp_path / "host"),
                   "--cas-jit", str(helper)])
    out = capsys.readouterr().out
    assert rc == 0 and "ARCANE_ENGINE_CMD=" in out and "libcas-battle.so" in out
    assert cli.main(["setup", "--apk", str(tmp_path / "missing.apk"), "--dir", str(tmp_path / "h2")]) == 1


def test_an_os_error_during_setup_is_a_setup_error(tmp_path, checked, monkeypatch):
    def broken(*a, **k):
        raise PermissionError(13, "Permission denied", str(tmp_path / "host"))

    monkeypatch.setattr(bh, "_install", broken)
    helper = tmp_path / "cas_jit"
    helper.write_bytes(b"helper")
    with pytest.raises(bh.SetupError, match="Permission denied"):
        bh.setup(make_apk(tmp_path / "game.apk"), tmp_path / "host", cas_jit=helper)
