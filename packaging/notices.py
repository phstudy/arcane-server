"""THIRD_PARTY_NOTICES for the desktop app: the licenses of everything packaging/build.py puts into it.

    python packaging/notices.py --out build/THIRD_PARTY_NOTICES.txt     (in the environment that runs PyInstaller)

Collected from that environment and this tree: CPython's LICENSE.txt; Tcl and Tk on macOS (the app's window;
packaging/licenses/); the license files of every Python distribution arcane-server needs at run time (its
dependencies in this environment, followed transitively); cas_jit's vendored Dynarmic and its externals
(native/cas_jit/third_party), the Boost headers it is built with and flatc (packaging/licenses/); the browser client
(its own LICENSE, from its build folder); PyInstaller's bootloader license.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DYNARMIC = ROOT / "native" / "cas_jit" / "third_party" / "dynarmic"
NATIVE = [
    ("Dynarmic (cas_jit's ARM recompiler): 0BSD", DYNARMIC / "LICENSE.txt"),
    ("fmt (in Dynarmic): MIT", DYNARMIC / "externals" / "fmt" / "LICENSE"),
    ("mcl (in Dynarmic): MIT", DYNARMIC / "externals" / "mcl" / "LICENSE"),
    ("oaknut (in Dynarmic): MIT", DYNARMIC / "externals" / "oaknut" / "LICENSE"),
    ("robin-map (in Dynarmic): MIT", DYNARMIC / "externals" / "robin-map" / "LICENSE"),
    ("xbyak (in Dynarmic): BSD-3-Clause", DYNARMIC / "externals" / "xbyak" / "COPYRIGHT"),
    ("zycore (in Dynarmic): MIT", DYNARMIC / "externals" / "zycore" / "LICENSE"),
    ("zydis (in Dynarmic): MIT", DYNARMIC / "externals" / "zydis" / "LICENSE"),
    ("Boost headers 1.89.0 (cas_jit's build): Boost Software License 1.0", HERE / "licenses" / "boost-LICENSE_1_0.txt"),
    ("flatc 23.5.26 (FlatBuffers compiler, imports the game data): Apache-2.0",
     HERE / "licenses" / "flatbuffers-LICENSE.txt"),
]


def _section(title: str, text: str) -> list[str]:
    return ["=" * 100, title, "=" * 100, text.strip(), ""]


def _python_license() -> str:
    import sysconfig

    for p in (Path(sys.base_prefix) / "LICENSE.txt",
              Path(sys.base_prefix) / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "LICENSE.txt",
              Path(sys.base_prefix) / "Lib" / "LICENSE.txt", Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt"):
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    raise SystemExit("CPython's LICENSE.txt not found in this Python")


def _dist_licenses(name: str) -> str:
    dist = metadata.distribution(name)
    files = [f for f in dist.files or () if "licen" in f.name.lower() or "copying" in f.name.lower()
             or "notice" in f.name.lower() or "/licenses/" in str(f)]
    texts = []
    for f in sorted(files, key=str):
        p = Path(dist.locate_file(f))
        if p.is_file():
            texts.append(f"--- {f}\n{p.read_text(encoding='utf-8', errors='replace').strip()}")
    if not texts:
        raise SystemExit(f"{name}: no license file in its installed metadata")
    return "\n\n".join(texts)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def runtime_distributions(root: str = "arcane-server") -> list[str]:
    """arcane-server's run-time dependencies installed here, followed transitively (extras and markers that do not
    apply are skipped), sorted."""
    from packaging.requirements import Requirement

    seen: set[str] = set()
    todo = [root]
    while todo:
        name = todo.pop()
        try:
            reqs = metadata.requires(name) or []
        except metadata.PackageNotFoundError:
            continue
        for r in map(Requirement, reqs):
            if r.marker is not None and not r.marker.evaluate({"extra": ""}):
                continue
            n = _norm(r.name)
            if n not in seen:
                seen.add(n)
                todo.append(r.name)
    installed = {_norm(d.metadata["Name"]) for d in metadata.distributions()}
    return sorted(seen & installed)


def notices(web_client: Path) -> str:
    out = ["Third-party software in this arcane-server program (arcane-server itself: GNU GPL version 3, see LICENSE).",
           ""]
    out += _section(f"CPython {sys.version.split()[0]}: Python Software Foundation License", _python_license())
    if sys.platform == "darwin":
        out += _section("Tcl: Tcl/Tk license (BSD-style)", (HERE / "licenses" / "tcl-license.terms").read_text(encoding="utf-8"))
        out += _section("Tk: Tcl/Tk license (BSD-style)", (HERE / "licenses" / "tk-license.terms").read_text(encoding="utf-8"))
    for name in runtime_distributions():
        dist = metadata.distribution(name)
        lic = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        lic = lic if len(lic) < 80 else ""
        out += _section(f"{dist.metadata['Name']} {dist.version}: {lic}".rstrip(": "), _dist_licenses(name))
    for title, path in NATIVE:
        out += _section(title, path.read_text(encoding="utf-8", errors="replace"))
    web_license = web_client / "LICENSE"
    out += _section("arcane-web (the browser client): GNU GPL version 3",
                    web_license.read_text(encoding="utf-8") if web_license.is_file() else "GNU General Public License version 3: "
                    "https://www.gnu.org/licenses/gpl-3.0.txt")
    pi = metadata.distribution("pyinstaller")
    out += _section(f"PyInstaller {pi.version} bootloader: GPL 2.0 or later with the bootloader exception "
                    "(the bundled program may be under any license)", _dist_licenses("pyinstaller"))
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--web-client", type=Path, required=True, help="the browser client's build folder")
    a = ap.parse_args(argv)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(notices(a.web_client), encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
