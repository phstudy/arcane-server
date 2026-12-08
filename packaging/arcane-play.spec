# PyInstaller spec of the desktop app; run by packaging/build.py, which stages the bundle (ARCANE_BUNDLE) first.
# Linux / Windows: one executable, dist/arcane-play-<platform>[.exe], a console program. macOS: dist/Arcane Play.app
# (its window: arcane_server/desktop/window.py), signed by ARCANE_CODESIGN_IDENTITY (hardened runtime) when set, so it
# can be notarized with the ticket stapled; Gatekeeper then opens it offline too.
#
# The server's code is not frozen into the archive: the bundle's src/ tree (with its .pyc) is put next to content/ and
# proto/, as in a checkout, and packaging/entry.py imports it from there. The analysis still starts from that code, so
# every third-party module it imports is collected.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
STAGE = Path(os.environ["ARCANE_BUNDLE"])
PLATFORM = os.environ["ARCANE_PLATFORM"]
sys.path.insert(0, str(STAGE / "src"))
from arcane_server.desktop.names import APP_NAME, BUNDLE_ID, MACOS_APP  # noqa: E402

datas = []
binaries = []
for f in sorted(STAGE.rglob("*")):
    if not f.is_file():
        continue
    rel = f.relative_to(STAGE)
    if rel.name in ("cas_jit", "cas_jit.exe", "flatc", "flatc.exe") and len(rel.parts) == 1:
        binaries.append((str(f), "."))
    else:
        datas.append((str(f), str(rel.parent)))

hidden = collect_submodules("arcane_server", filter=lambda name: ".tests" not in name)
# V8 for the battle server's lookahead (the `lookahead` extra): imported only when a planner starts, so the analysis
# does not see it; its native library and data files with it
v8_datas, v8_binaries, v8_hidden = collect_all("py_mini_racer")
datas += v8_datas
binaries += v8_binaries
hidden += v8_hidden
a = Analysis([str(ROOT / "packaging" / "entry.py")], pathex=[str(STAGE / "src")], datas=datas, binaries=binaries,
             hiddenimports=hidden, excludes=["pytest", "UnityPy", "_pytest"] + ([] if sys.platform == "darwin"
                                                                             else ["tkinter"]),
             noarchive=False)
# the server's own modules come from the bundle's src/ tree, not the archive
a.pure = [entry for entry in a.pure if not entry[0].split(".")[0] == "arcane_server"]
pyz = PYZ(a.pure)

if sys.platform == "darwin":
    identity = os.environ.get("ARCANE_CODESIGN_IDENTITY") or None
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=APP_NAME, console=False, upx=False,
              strip=False, codesign_identity=identity)
    coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False, strip=False)
    app = BUNDLE(coll, name=MACOS_APP, bundle_identifier=BUNDLE_ID, version=None,
                 info_plist={"NSHighResolutionCapable": True}, codesign_identity=identity)
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=f"{APP_NAME}-{PLATFORM}", console=True, upx=False,
              strip=False, runtime_tmpdir=None)
