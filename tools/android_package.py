"""Package the server for the patcher's offline variant (it runs the server on the phone).

    uv run python tools/android_package.py [--out dist]
    uv run python tools/android_package.py --record-app-contract --min-app X.Y.Z

Writes <out>/arcane-server-android-<version>.zip (src/arcane_server, content, proto: the tracked files of those
folders, laid out as in the repo so the server finds its content; and ENGINE_HOSTS: the battle engine's hosts for the
app's battle server, built from native/cas_jit, which the patcher puts into the APK: a downloaded update cannot
run them, so an update keeps the app's, and the engine protocol between them is part of the app contract), <zip>.sha256 and arcane-server-update.json, the
file an offline app built with arcane-patcher reads to update its server by itself (version, min_app, the zip's name,
sha256 and size; the release attaches it, and the app takes it from the latest release). No client data goes in; the
phone imports that separately. The zip is reproducible (fixed timestamps and order), so its sha256 can be pinned.

min_app is the oldest offline app (the version of the patch file it was built with) this server runs in. It is
recorded in APP_CONTRACT with what the app brings for the server: the Python packages and Python version, the content
pins the app checked its content set against, and what the app's launcher reads from the server (the account picker's
tables and routes). When any of that changes, the build stops until --record-app-contract records it with a higher
min_app: older apps then keep their server and tell the player to rebuild the app instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("src/arcane_server", "content", "proto")
FILES = ("LICENSE", "README.md")  # the license travels with every copy (GPL sections 4 and 5)
EPOCH = (1980, 1, 1, 0, 0, 0)
UPDATE_NAME = "arcane-server-update.json"
APP_CONTRACT = ROOT / "tools" / "android_app.json"
# the content pins of content/clients/<release>.json the app checks its content set with (the patcher's
# patchfile.CONTENT_PIN_FIELDS)
CONTENT_PIN_FIELDS = ("metadata_sha256", "gamedata_sha256", "gamedata_json_sha256", "localization_sha256")
VERSION = re.compile(r"\d+(\.\d+)*")
CAS_JIT_OUT = ROOT / "native" / "cas_jit" / "out"
# the zip's engine hosts: name in the zip -> native/cas_jit's output (build.py host --android <abi>). The x86_64
# Android one runs the arm64 engine on PC emulators; an arm64 phone loads the engine as is (native_host.py).
ENGINE_HOSTS = {"native/android-x64/cas_jit": "android-x64/cas_jit"}
ENGINE_PROTOCOL = ROOT / "native" / "cas_jit" / "src" / "protocol.h"  # battle_server/engine.py speaks it


class ContractError(SystemExit):
    pass


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def version_tuple(v: str) -> tuple[int, ...]:
    if not VERSION.fullmatch(v):
        raise ContractError(f"bad version {v!r} (digits and dots, e.g. 0.7.0)")
    return tuple(int(x) for x in v.split("."))


def files(root: Path = ROOT) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--cached", "--", *FOLDERS, *FILES],
                         check=True, capture_output=True).stdout.decode()  # tracked files only: nothing stray
    return sorted(p for p in out.split("\0") if p and (root / p).is_file() and "__pycache__" not in p
                  and not p.endswith((".pyc", ".DS_Store")))


def app_contract(root: Path = ROOT) -> dict:
    """What the offline app brings for this server, read from the tree."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    pins = {}
    for f in sorted((root / "content" / "clients").glob("*.json")):
        release = json.loads(f.read_text(encoding="utf-8"))
        pins[f.stem] = {k: release[k] for k in CONTENT_PIN_FIELDS if k in release}
    picker = (root / "src" / "arcane_server" / "account_picker.py").read_text(encoding="utf-8")
    schema = re.search(r"^LIST_SCHEMA_VERSION = (\d+)", picker, re.M)
    protocol = root / ENGINE_PROTOCOL.relative_to(ROOT)
    return {
        "python": project.get("requires-python", ""),
        # the app's engine hosts (ENGINE_HOSTS) come with the app: a server speaking another protocol needs a new one
        "engine_protocol": hashlib.sha256(protocol.read_bytes()).hexdigest() if protocol.exists() else None,
        "dependencies": sorted(project.get("dependencies", [])),
        "content_pins": pins,
        "account_picker": {
            "list_schema_version": int(schema.group(1)) if schema else None,
            "routes": sorted(re.findall(r'add_(?:get|post)\("(/offline/[^"]*)"', picker)),
        },
    }


def read_recorded(path: Path = APP_CONTRACT) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def contract_problems(root: Path = ROOT, path: Path = APP_CONTRACT) -> list[str]:
    """What changed in the app contract since min_app was recorded (empty: nothing)."""
    recorded = read_recorded(path)
    now = app_contract(root)
    changed = [k for k in sorted(set(now) | set(recorded["contract"])) if now.get(k) != recorded["contract"].get(k)]
    if not changed:
        return []
    return [f"{k} changed since min_app {recorded['min_app']} was recorded: {recorded['contract'].get(k)!r} -> "
            f"{now.get(k)!r}" for k in changed]


def record(min_app: str, root: Path = ROOT, path: Path = APP_CONTRACT) -> None:
    """Record the current app contract with `min_app`, which must be above the recorded one when the contract
    changed (an app that brings the old one cannot run this server)."""
    version_tuple(min_app)
    if path.exists():
        old = read_recorded(path)
        if contract_problems(root, path) and version_tuple(min_app) <= version_tuple(old["min_app"]):
            raise ContractError(f"the app contract changed: min_app must be above {old['min_app']} (the first "
                                "arcane-patcher version whose offline app brings what this server needs)")
    path.write_text(json.dumps({"min_app": min_app, "contract": app_contract(root)}, indent=1, sort_keys=True)
                    + "\n", encoding="utf-8")


def check_contract(root: Path = ROOT, path: Path = APP_CONTRACT) -> str:
    """min_app, when the recorded contract is the tree's; ContractError naming what changed otherwise."""
    if problems := contract_problems(root, path):
        raise ContractError(
            "the offline app contract changed (" + "; ".join(problems) + "). An app built before this change cannot "
            "run this server: record it with a higher min_app, `uv run python tools/android_package.py "
            "--record-app-contract --min-app X.Y.Z` (X.Y.Z: the arcane-patcher release that brings it)")
    return read_recorded(path)["min_app"]


def build(out_dir: Path, cas_jit_out: Path | None = None) -> tuple[Path, Path]:
    """cas_jit_out: native/cas_jit's output folder (CAS_JIT_OUT by default)."""
    min_app = check_contract()
    hosts = {name: (cas_jit_out or CAS_JIT_OUT) / built for name, built in ENGINE_HOSTS.items()}
    if missing := [str(f) for f in hosts.values() if not f.is_file()]:
        raise SystemExit(f"android_package: no engine host at {', '.join(missing)}: build it with `python "
                         "native/cas_jit/build.py guest && python native/cas_jit/build.py host --android x86_64`")
    out_dir.mkdir(parents=True, exist_ok=True)
    z = out_dir / f"arcane-server-android-{version()}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in files():
            info = zipfile.ZipInfo(rel, EPOCH)
            info.external_attr = 0o644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, (ROOT / rel).read_bytes())
        for name, built in hosts.items():
            info = zipfile.ZipInfo(name, EPOCH)
            info.external_attr = 0o755 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, built.read_bytes())
    data = z.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    sha = z.with_name(z.name + ".sha256")
    sha.write_text(f"{digest}  {z.name}\n", encoding="utf-8")
    update = {"format": 1, "version": version(), "min_app": min_app,
              "zip": {"name": z.name, "sha256": digest, "size": len(data)}}
    (out_dir / UPDATE_NAME).write_text(json.dumps(update, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return z, sha


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    ap.add_argument("--record-app-contract", action="store_true", help=f"record the app contract in {APP_CONTRACT.name}")
    ap.add_argument("--min-app", help="with --record-app-contract: the oldest app version this server runs in")
    a = ap.parse_args()
    if a.record_app_contract:
        if not a.min_app:
            ap.error("--record-app-contract needs --min-app")
        record(a.min_app)
        print(f"recorded {APP_CONTRACT.relative_to(ROOT)} (min_app {a.min_app})")
        return 0
    z, sha = build(a.out)
    print(z, sha.read_text(encoding="utf-8").split()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
