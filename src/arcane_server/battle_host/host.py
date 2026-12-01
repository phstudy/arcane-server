"""The battle host under var/battle_host/ and its setup (tools/battle_host.py setup).

    var/battle_host/
      libcas-battle.so    the battle engine, from the player's APK
      cas_jit[.exe]       the helper, only when setup downloaded this version's release build of it

The helper, cas_jit (native/cas_jit), runs the engine library's arm64 machine code in a JIT against its own small C
library, on Linux, macOS and Windows, x64 and arm64: nothing else from Android is needed. Which helper runs it: the
one bundled in the desktop app, else a local build (native/cas_jit/build.py), else the release build setup fetched.
"""

from __future__ import annotations

import importlib.metadata
import os
import platform as platform_module
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from arcane_server.config import PROJECT_ROOT, VAR_DIR
from arcane_server.downloads import SERVER_RELEASES, DownloadError, ReleaseAsset, fetch_release_asset

DEFAULT_ROOT = VAR_DIR / "battle_host"
ENGINE_IN_APK = "lib/arm64-v8a/libcas-battle.so"
ENGINE_FILE = "libcas-battle.so"
EXE = ".exe" if os.name == "nt" else ""
HELPER = f"cas_jit{EXE}"
CHECK_TIMEOUT_S = 120.0
HELPER_BUILD_HINT = ("build it with `python native/cas_jit/build.py` (CMake, a C++20 compiler, and the Android NDK "
                     "or clang with ld.lld for its guest part), which setup then finds")

Platform = tuple[str, str]  # (platform.system(), platform.machine())


class SetupError(Exception):
    """Setup cannot go on; the message says what to do."""


def current_platform() -> Platform:
    return platform_module.system(), platform_module.machine()


def platform_name(p: Platform | None = None) -> str:
    """os-arch as the release and native/cas_jit/build.py name builds: linux-x64, linux-arm64, macos-arm64,
    macos-x64, windows-x64."""
    system, machine = p or current_platform()
    os_name = {"Darwin": "macos", "Windows": "windows"}.get(system, system.lower())
    return f"{os_name}-{'arm64' if machine.lower() in ('arm64', 'aarch64') else 'x64'}"


def helper_asset(version: str | None = None, p: Platform | None = None) -> ReleaseAsset:
    """This platform's cas_jit of a server release (.github/workflows/release.yml builds and attaches it)."""
    version = version or importlib.metadata.version("arcane-server")
    exe = ".exe" if (p or current_platform())[0] == "Windows" else ""
    return ReleaseAsset(SERVER_RELEASES, version, f"cas_jit-{platform_name(p)}-{version}{exe}")


def bundled_helper() -> Path | None:
    """The helper inside the desktop app (packaging/arcane-server.spec puts it next to the code)."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) / HELPER if getattr(sys, "frozen", False) and meipass else None


def local_build(p: Platform | None = None) -> Path:
    """Where native/cas_jit/build.py puts this platform's helper."""
    return PROJECT_ROOT / "native" / "cas_jit" / "out" / platform_name(p) / HELPER


def program_found(arg: str) -> bool:
    """An argv[0] that can run: an absolute path that exists, or a name on PATH."""
    return Path(arg).exists() if os.path.isabs(arg) else shutil.which(arg) is not None


def _elf_machine(data: bytes) -> int | None:
    return int.from_bytes(data[18:20], "little") if data[:4] == b"\x7fELF" and len(data) >= 20 else None


AARCH64 = 183


@dataclass(frozen=True)
class BattleHost:
    root: Path

    @property
    def engine(self) -> Path:
        return self.root / ENGINE_FILE

    @property
    def downloaded_helper(self) -> Path:
        return self.root / HELPER

    def helper(self) -> Path:
        """The helper to run: the bundled one, else the local build, else the one setup downloaded."""
        for candidate in (bundled_helper(), local_build()):
            if candidate is not None and candidate.is_file():
                return candidate
        return self.downloaded_helper

    def engine_argv(self) -> tuple[str, ...]:
        return str(self.helper()), str(self.engine)

    def missing_files(self) -> list[Path]:
        """The host's files that are not there (setup puts them there)."""
        return [f for f in (self.engine, self.helper()) if not f.is_file()]

    def problems(self) -> list[str]:
        if missing := self.missing_files():
            return [f"battle host incomplete, missing {', '.join(map(str, missing))}: run tools/battle_host.py setup "
                    "--apk <APK>"]
        return []


def _read_engine(apk: Path) -> bytes:
    try:
        with zipfile.ZipFile(apk) as z:
            return z.read(ENGINE_IN_APK)
    except FileNotFoundError:
        raise SetupError(f"{apk}: no such file") from None
    except zipfile.BadZipFile:
        raise SetupError(f"{apk}: not an APK (zip)") from None
    except KeyError:
        raise SetupError(f"{apk} has no {ENGINE_IN_APK}: give the game's arm64 APK (a base APK with arm64 "
                         "libraries, or its split_config.arm64_v8a.apk)") from None


def _install(data: bytes, dest: Path, mode: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".new")
    tmp.write_bytes(data)
    tmp.chmod(mode)
    os.replace(tmp, dest)


def _ensure_helper(host: BattleHost, cas_jit: Path | None, log: Callable[[str], None]) -> None:
    """`cas_jit` when given (copied into the host), else the bundled helper or the local build when there, else this
    version's release build (checked against its published sha256)."""
    if cas_jit is not None:
        if not cas_jit.is_file():
            raise SetupError(f"no cas_jit helper at {cas_jit}: leave out --cas-jit to use the release's, or "
                             f"{HELPER_BUILD_HINT}")
        _install(cas_jit.read_bytes(), host.downloaded_helper, 0o755)
        return
    if host.helper().is_file():
        return
    asset = helper_asset()
    tmp = host.root / (HELPER + ".download")
    try:
        fetch_release_asset(asset, tmp, log)
        _install(tmp.read_bytes(), host.downloaded_helper, 0o755)
    except DownloadError as e:
        raise SetupError(f"{e}; or {HELPER_BUILD_HINT}") from None
    finally:
        tmp.unlink(missing_ok=True)


def check_engine(host: BattleHost) -> str:
    """Load the engine in the helper (`cas_jit --check`): its first line, e.g. "engine version 1". SetupError when the
    helper cannot load it."""
    try:
        r = subprocess.run([str(host.helper()), "--check", str(host.engine)], capture_output=True, text=True, encoding="utf-8",
                           timeout=CHECK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SetupError(f"cannot run the battle engine helper {host.helper()}: {e}") from None
    if r.returncode != 0:
        raise SetupError(f"the battle engine helper cannot load {host.engine}: "
                         f"{(r.stderr or r.stdout).strip() or f'exit {r.returncode}'}")
    return (r.stdout.splitlines() or [""])[0]


def setup(apk: Path, root: Path = DEFAULT_ROOT, *, cas_jit: Path | None = None,
          log: Callable[[str], None] = print) -> BattleHost:
    """Build the battle host in `root`: the engine library from `apk`, the helper, and a check that the helper loads
    the engine. Every failure is a SetupError whose message says what to do."""
    try:
        engine = _read_engine(apk)
        if _elf_machine(engine) != AARCH64:
            raise SetupError(f"{apk}: {ENGINE_IN_APK} is not an arm64 library")
        root.mkdir(parents=True, exist_ok=True)
        host = BattleHost(root)
        _ensure_helper(host, cas_jit, log)
        _install(engine, host.engine, 0o644)
        log(f"battle engine loaded: {check_engine(host)}")
    except OSError as e:
        raise SetupError(f"{e.filename or root}: {e.strerror or e}") from None
    return host
