"""Build the desktop app, Arcane Play, for this platform: dist/arcane-play-<platform>[.exe] (macOS: dist/Arcane Play.app).

    uv run --no-sync python packaging/build.py [--web-client DIR] [--cas-jit PATH] [--flatc PATH]
      (in the release environment: UV_PROJECT_ENVIRONMENT=build/release-venv uv sync --locked --no-dev --group release)

Stages build/bundle/ and runs PyInstaller on packaging/arcane-play.spec. The bundle holds:
  src/arcane_server, content, proto, LICENSE, README.md   this repository's tracked files (as tools/android_package.py
                                                           packs them), the code with unchecked-hash .pyc beside it
  web_client/          the browser client: --web-client, else the arcane-web release this server version serves
                       (local.WEB_CLIENT_VERSION, checked against its sha256)
  cas_jit[.exe]        the battle engine helper: --cas-jit, else native/cas_jit/out/<platform>/ (build.py builds it)
  flatc[.exe]          flatc 23.5.26 (import-client without a gamedata JSON): --flatc, else built from its pinned
                       source release (CMake) into build/flatc/
  THIRD_PARTY_NOTICES.txt                                 packaging/notices.py
macOS: PyInstaller signs the app by ARCANE_CODESIGN_IDENTITY when set (else ad hoc); then cas_jit inside it is signed
again with the hardened runtime and packaging/cas_jit.entitlements.plist (its JIT needs allow-jit; PyInstaller's
own signature carries no entitlements) and the app resealed.
"""

from __future__ import annotations

import argparse
import compileall
import hashlib
import os
import platform
import py_compile
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / "build"
STAGE = BUILD / "bundle"
EXE = ".exe" if os.name == "nt" else ""
FLATC = ("https://github.com/google/flatbuffers/archive/refs/tags/v23.5.26.tar.gz",
         "1cce06b17cddd896b6d73cc047e36a254fb8df4d7ea18a46acf16c4c0cd3f3f3", "flatbuffers-23.5.26")
ENTITLEMENTS = HERE / "cas_jit.entitlements.plist"

sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "src"))

from android_package import files as tracked_files  # noqa: E402

from arcane_server.battle_host.host import local_build, platform_name  # noqa: E402
from arcane_server.desktop.names import MACOS_APP  # noqa: E402


def stage_code() -> None:
    for rel in tracked_files():
        dest = STAGE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest)
    # bytecode beside the sources, valid whatever the extracted files' times are
    ok = compileall.compile_dir(STAGE / "src", quiet=1, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    if not ok:
        sys.exit("build.py: the code does not compile")


def stage_web_client(web_client: Path | None) -> None:
    from arcane_server.local import WEB_CLIENT_STAMP, fetch_web_client

    dest = STAGE / "web_client"
    if web_client:
        if not (web_client / "index.html").is_file():
            sys.exit(f"build.py: {web_client} has no index.html (the browser client's build folder)")
        shutil.copytree(web_client, dest)
    else:
        fetch_web_client(dest)
        (dest / WEB_CLIENT_STAMP).unlink(missing_ok=True)


def build_flatc() -> Path:
    url, sha256, folder = FLATC
    out = BUILD / "flatc"
    exe = next((p for p in (out / "build" / f"flatc{EXE}", out / "build" / "Release" / f"flatc{EXE}") if p.is_file()),
               None)
    if exe:
        return exe
    out.mkdir(parents=True, exist_ok=True)
    archive = out / "flatbuffers.tar.gz"
    with urllib.request.urlopen(url, timeout=60) as r, archive.open("wb") as f:
        shutil.copyfileobj(r, f)
    if hashlib.sha256(archive.read_bytes()).hexdigest() != sha256:
        sys.exit(f"build.py: {url} does not have the pinned sha256")
    with tarfile.open(archive) as t:
        t.extractall(out, filter="data")
    archive.unlink()
    args = ["cmake", "-S", str(out / folder), "-B", str(out / "build"), "-DCMAKE_BUILD_TYPE=Release",
            "-DFLATBUFFERS_BUILD_TESTS=OFF", "-DFLATBUFFERS_BUILD_FLATLIB=OFF", "-DFLATBUFFERS_BUILD_FLATHASH=OFF",
            "-DCMAKE_POLICY_VERSION_MINIMUM=3.5"]
    if sys.platform == "darwin":
        args += [f"-DCMAKE_OSX_ARCHITECTURES={platform.machine()}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0"]
    if os.name == "nt":
        args += ["-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded"]
    subprocess.run(args, check=True)
    subprocess.run(["cmake", "--build", str(out / "build"), "--config", "Release", "--target", "flatc", "--parallel"],
                   check=True)
    return build_flatc()


def sign(binary: Path, entitlements: Path | None = None, runtime: bool = False) -> None:
    """macOS: Developer ID with the hardened runtime when ARCANE_CODESIGN_IDENTITY names one, else ad hoc (with the
    hardened runtime only when asked: cas_jit, so a local build meets the same JIT rule as a release)."""
    identity = os.environ.get("ARCANE_CODESIGN_IDENTITY") or "-"
    cmd = ["codesign", "--force", "--sign", identity, "--timestamp" if identity != "-" else "--timestamp=none"]
    if identity != "-" or runtime:
        cmd += ["--options", "runtime"]
    if entitlements:
        cmd += ["--entitlements", str(entitlements)]
    subprocess.run([*cmd, str(binary)], check=True)


def stage_native(cas_jit: Path | None, flatc: Path | None) -> None:
    helper = cas_jit or local_build()
    if not helper.is_file():
        sys.exit(f"build.py: no cas_jit at {helper}: build it with python native/cas_jit/build.py")
    shutil.copy2(helper, STAGE / f"cas_jit{EXE}")
    shutil.copy2(flatc or build_flatc(), STAGE / f"flatc{EXE}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--web-client", type=Path, help="the browser client's build folder (default: the release's)")
    ap.add_argument("--cas-jit", type=Path, help="the cas_jit helper (default: the local build)")
    ap.add_argument("--flatc", type=Path, help="flatc 23.5.26 (default: built from source)")
    a = ap.parse_args(argv)
    shutil.rmtree(STAGE, ignore_errors=True)
    STAGE.mkdir(parents=True)
    stage_code()
    stage_web_client(a.web_client)
    stage_native(a.cas_jit, a.flatc)
    subprocess.run([sys.executable, str(HERE / "notices.py"), "--out", str(STAGE / "THIRD_PARTY_NOTICES.txt"),
                    "--web-client", str(STAGE / "web_client")], check=True)
    env = {**os.environ, "ARCANE_BUNDLE": str(STAGE), "ARCANE_PLATFORM": platform_name()}
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(ROOT / "dist"),
                    "--workpath", str(BUILD / "pyinstaller"), str(HERE / "arcane-play.spec")], check=True, env=env)
    if sys.platform == "darwin":
        app = ROOT / "dist" / MACOS_APP
        sign(app / "Contents" / "Frameworks" / "cas_jit", ENTITLEMENTS, runtime=True)
        sign(app)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
