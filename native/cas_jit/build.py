"""Build cas_jit, the battle engine host (CMakeLists.txt), and its guest parts.

    python native/cas_jit/build.py guest              the guest C library and the test engine (AArch64 ELF, out/guest/)
    python native/cas_jit/build.py host [--shim F]    cas_jit and cas_jit_tests for this machine (out/<platform>/)
    python native/cas_jit/build.py host --android x86_64
                                                      both for x86_64 Android (out/android-x64/), with the NDK
    python native/cas_jit/build.py test               runs cas_jit_tests against out/guest/
    python native/cas_jit/build.py                    all three

The guest parts are platform independent: the release builds them once and every platform's host build embeds the
same shim. They need clang and ld.lld that target aarch64: the Android NDK's (ANDROID_NDK, or the newest NDK under
the Android SDK), or CAS_JIT_GUEST_CLANG / ld.lld on PATH. The host build needs CMake, a C++20 compiler and the Boost
headers: BOOST_ROOT, else the pinned Boost release (BOOST below, checked against its sha256) fetched into out/.
macOS: --arch x86_64 or arm64 builds for that architecture (an Intel build runs under Rosetta on Apple silicon).
--android x86_64 cross-builds for x86_64 Android (PC Android emulators, whose apps run the arm64 game translated but
whose own processes are x86_64) with the NDK's CMake toolchain, API level ANDROID_API; its tests run on the device
(adb push both programs and out/guest/, then run cas_jit_tests SHIM.so TEST_ENGINE.so there).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
GUEST_OUT = OUT / "guest"
GUEST_FLAGS = ["--target=aarch64-linux-android24", "-O2", "-fPIC", "-shared", "-nostdlib", "-ffreestanding",
               "-fuse-ld=lld", "-Wl,--build-id=none", "-Wl,--hash-style=both", "-Wall", "-Wextra", "-Werror"]
GUEST_PARTS = {
    # the shim is the guest's C library: no stack protector of its own (it implements __stack_chk_fail)
    "shim.so": ["guest/shim.c", "-fno-stack-protector", "-fvisibility=hidden", "-Wno-unused-parameter"],
    # the test engine reads the TPIDR_EL0 stack guard in every function, as the real engine does
    "test_engine.so": ["guest/test_engine.c", "-DCAS_GUEST", "-fstack-protector-all", "-fvisibility=hidden",
                       "-Wno-unused-parameter"],
}
# Boost headers for Dynarmic (header-only use): the release's archive without docs, sha256 as published beside it.
BOOST = ("https://github.com/boostorg/boost/releases/download/boost-1.89.0/boost-1.89.0-b2-nodocs.tar.xz",
         "875cc413afa6b86922b6df3b2ad23dec4511c8a741753e57c1129e7fa753d700", "boost-1.89.0")
EXE = ".exe" if os.name == "nt" else ""
ANDROID_API = 24  # Android 7.0: the level the guest parts target
ANDROID_ABIS = {"x86_64": "android-x64"}  # --android ABI: the release platform name


def platform_name(arch: str | None = None) -> str:
    """os-arch as the release names it: linux-x64, linux-arm64, macos-arm64, macos-x64, windows-x64."""
    system = {"Darwin": "macos", "Windows": "windows"}.get(platform.system(), platform.system().lower())
    machine = (arch or platform.machine()).lower()
    return f"{system}-{'arm64' if machine in ('arm64', 'aarch64') else 'x64'}"


def _ndk() -> Path | None:
    """ANDROID_NDK (or ANDROID_NDK_HOME), else the newest NDK under the Android SDK."""
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or str(Path.home() / "Library/Android/sdk")
    ndk = os.environ.get("ANDROID_NDK") or os.environ.get("ANDROID_NDK_HOME")
    if not ndk:
        found = sorted(Path(sdk).glob("ndk/*"), key=lambda p: [int(x) for x in p.name.split(".") if x.isdigit()])
        ndk = str(found[-1]) if found else ""
    return Path(ndk) if ndk else None


def _ndk_tools() -> tuple[str, str] | None:
    ndk = _ndk()
    if not ndk:
        return None
    for clang in ndk.glob("toolchains/llvm/prebuilt/*/bin/clang" + EXE):
        return str(clang), str(clang.parent)
    return None


def guest() -> None:
    clang = os.environ.get("CAS_JIT_GUEST_CLANG")
    tool_dir = None
    if not clang:
        ndk = _ndk_tools()
        if ndk:
            clang, tool_dir = ndk
        elif shutil.which("clang") and shutil.which("ld.lld"):
            clang = shutil.which("clang")
        else:
            sys.exit("build.py guest: no aarch64 clang + ld.lld: set ANDROID_NDK (the Android NDK) or "
                     "CAS_JIT_GUEST_CLANG, or put clang and ld.lld on PATH")
    GUEST_OUT.mkdir(parents=True, exist_ok=True)
    extra = [f"-B{tool_dir}"] if tool_dir else []
    for name, (source, *flags) in GUEST_PARTS.items():
        out = GUEST_OUT / name
        subprocess.run([clang, *GUEST_FLAGS, *extra, *flags, "-o", str(out), str(HERE / source)], check=True)
        print(f"built {out}")


def _boost_root() -> Path:
    if os.environ.get("BOOST_ROOT"):
        return Path(os.environ["BOOST_ROOT"])
    url, sha256, folder = BOOST
    root = OUT / folder
    if (root / "boost" / "version.hpp").is_file():
        return root
    OUT.mkdir(parents=True, exist_ok=True)
    archive = OUT / url.rsplit("/", 1)[1]
    print(f"fetching {url}")
    with urllib.request.urlopen(url, timeout=60) as r, archive.open("wb") as f:
        shutil.copyfileobj(r, f)
    h = hashlib.sha256(archive.read_bytes()).hexdigest()
    if h != sha256:
        archive.unlink()
        sys.exit(f"build.py: {archive.name} has sha256 {h}, expected {sha256}")
    staged = OUT / (folder + ".partial")
    shutil.rmtree(staged, ignore_errors=True)
    with tarfile.open(archive) as t:
        members = [m for m in t.getmembers() if m.name.startswith(f"{folder}/boost/") and (m.isfile() or m.isdir())]
        t.extractall(staged, members=members, filter="data")
    (staged / folder).rename(root)
    shutil.rmtree(staged)
    archive.unlink()
    return root


def host(shim: Path, arch: str | None, android: str | None = None) -> Path:
    if not shim.is_file():
        sys.exit(f"build.py host: no guest C library at {shim}: run build.py guest first (or pass --shim)")
    name = ANDROID_ABIS[android] if android else platform_name(arch)
    build = OUT / "build" / name
    boost = _boost_root()
    args = ["cmake", "-S", str(HERE), "-B", str(build), f"-DCAS_JIT_SHIM={shim.resolve()}",
            f"-DBOOST_ROOT={boost}", "-DBoost_NO_SYSTEM_PATHS=ON", "-DCMAKE_BUILD_TYPE=Release"]
    if android:
        ndk = _ndk()
        toolchain = ndk / "build/cmake/android.toolchain.cmake" if ndk else None
        if not (toolchain and toolchain.is_file()):
            sys.exit("build.py host --android: no Android NDK: set ANDROID_NDK to its folder")
        # the C++ runtime linked in: one self-contained executable, as on the other platforms
        args += [f"-DCMAKE_TOOLCHAIN_FILE={toolchain}", f"-DANDROID_ABI={android}",
                 f"-DANDROID_PLATFORM=android-{ANDROID_API}", "-DANDROID_STL=c++_static",
                 # the toolchain confines header searches to the NDK's sysroot, so BOOST_ROOT alone is not found
                 f"-DBoost_INCLUDE_DIR={boost}",
                 # the toolchain compiles with -g also for Release: without debug information, 4.5 MB instead of 55
                 "-DCMAKE_EXE_LINKER_FLAGS=-Wl,--strip-all"]
    elif platform.system() == "Darwin":
        args += [f"-DCMAKE_OSX_ARCHITECTURES={arch or platform.machine()}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0"]
    if shutil.which("ninja") and os.name != "nt":
        args += ["-G", "Ninja"]
    subprocess.run(args, check=True)
    # every core, unless CMAKE_BUILD_PARALLEL_LEVEL sets the number of jobs (a bare --parallel would override it)
    jobs = [] if os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL") else ["--parallel"]
    subprocess.run(["cmake", "--build", str(build), "--config", "Release", *jobs], check=True)
    dest = OUT / name
    dest.mkdir(parents=True, exist_ok=True)
    for exe in ("cas_jit", "cas_jit_tests"):
        built = next(p for p in (build / f"{exe}{EXE}", build / "Release" / f"{exe}{EXE}") if p.is_file())
        # a new file renamed over the old one: a helper running from it keeps its copy (writing into a running
        # executable fails on Linux, ETXTBSY)
        tmp = dest / f"{exe}{EXE}.new"
        shutil.copy2(built, tmp)
        os.replace(tmp, dest / f"{exe}{EXE}")
    print(f"built {dest / ('cas_jit' + EXE)}")
    return dest


def test(arch: str | None) -> None:
    tests = OUT / platform_name(arch) / f"cas_jit_tests{EXE}"
    cmd = [str(tests), str(GUEST_OUT / "shim.so"), str(GUEST_OUT / "test_engine.so")]
    if platform.system() == "Darwin" and arch:
        cmd = ["arch", f"-{arch}", *cmd]
    subprocess.run(cmd, check=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("step", nargs="?", choices=["guest", "host", "test", "all"], default="all")
    ap.add_argument("--shim", type=Path, default=GUEST_OUT / "shim.so", help="the guest C library to embed")
    ap.add_argument("--arch", choices=["x86_64", "arm64"], help="macOS: the architecture to build for")
    ap.add_argument("--android", choices=sorted(ANDROID_ABIS), help="cross-build the host for this Android ABI")
    a = ap.parse_args()
    if a.android and a.step in ("test", "all"):
        ap.error("--android: the tests run on the device (see the header); use the guest and host steps")
    if a.step in ("guest", "all"):
        guest()
    if a.step in ("host", "all"):
        host(a.shim, a.arch, a.android)
    if a.step in ("test", "all"):
        test(a.arch)


if __name__ == "__main__":
    main()
