"""Set up the battle server's engine host from the game's APK.

    uv run python tools/battle_host.py setup --apk <the game's arm64 APK>
        [--cas-jit PATH]       the helper; default: native/cas_jit/out/<platform>/cas_jit when built, else this
                               version's release build (checked against its sha256)
        [--dir var/battle_host]

Copies the engine library (lib/arm64-v8a/libcas-battle.so) from the APK, installs the helper when needed, and checks
that the helper loads the engine (arcane_server.battle_host). The battle server uses var/battle_host/ when
ARCANE_ENGINE_CMD is unset.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

from arcane_server.battle_host import host as bh


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="battle_host.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("setup", help="set up the battle host from the game's APK")
    s.add_argument("--apk", type=Path, required=True, help="the game's arm64 APK (has lib/arm64-v8a/libcas-battle.so)")
    s.add_argument("--cas-jit", type=Path,
                   help="the cas_jit helper (default: the local build, else this version's release)")
    s.add_argument("--dir", type=Path, default=bh.DEFAULT_ROOT, help="where to set up the host")
    args = ap.parse_args(argv)
    try:
        host = bh.setup(args.apk, args.dir.resolve(), cas_jit=args.cas_jit)
    except bh.SetupError as e:
        print(f"battle_host setup: {e}", file=sys.stderr)
        return 1
    cmd = shlex.join(host.engine_argv())
    print(f"Battle host ready in {host.root}")
    if host.root == bh.DEFAULT_ROOT.resolve():
        print("The battle server uses it by default; the engine command is")
    else:
        print("Start the battle server with")
    print(f"  ARCANE_ENGINE_CMD={shlex.quote(cmd)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
