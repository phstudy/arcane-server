"""Run battle bootstraps through one or more battle engine helpers and compare what they answer.

    uv run python tools/engine_compare.py BOOTSTRAP... --engine NAME=COMMAND [--engine NAME=COMMAND ...]
        [--runs N] [--seconds 300] [--seeded-random] [--every K] [--dump DIR] [--gamedata JSON]

Every BOOTSTRAP (a serialized BattleLib_Bootstrap file, or a folder searched for *.bin) is played with every player
on auto (tick 0.1 s at speed 4, the clock passed to the engine fixed), RUNS times per engine, each run in a fresh
helper process. COMMAND is a helper command as ARCANE_ENGINE_CMD takes it, e.g. the battle host's cas_jit with
`--fixed-time 1700000000` (reproducible), or another build of the engine host to cross-check against. Prints one JSON
line per battle and engine run (sha256 of every update result, counts, winner, seconds), then per bootstrap whether
each engine's runs agree with each other and with the first engine's.

--seeded-random replaces the battle script's Math.random by a fixed-seed generator (a prefix added to the
decompressed script), so engines whose clocks differ still draw the same numbers; the engine itself also seeds its
script heap from the clock, so only a fixed clock makes runs byte-identical. --dump writes each run's decoded updates
to DIR/<bootstrap>.<engine>.<run>.txt for diffing. The battle script comes from the content set's gamedata
(--gamedata, default the imported set's gamedata-static.json).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

from arcane_server.battle_server import engine as ops
from arcane_server.config import load_settings
from arcane_server.gamedata import Gamedata
from arcane_server.proto import serverproto_pb2 as pb

PM = pb.BattleLib_PlayerMessage
TICK, SPEED, NOW = 0.1, 4.0, 1_700_000_000
SCRIPT_MAGIC = b"//$sz"
SEEDED_RANDOM = (b"Math.random=(function(){var s=123456789;return function(){s=(s*1103515245+12345)%2147483648;"
                 b"return s/2147483648;};})();\n")


def seeded(script: bytes) -> bytes:
    """The script with Math.random replaced by a fixed-seed generator (compressed scripts: //$sz, u32 size, zlib)."""
    if script.startswith(SCRIPT_MAGIC):
        plain = zlib.decompress(script[len(SCRIPT_MAGIC) + 4:])
        out = SEEDED_RANDOM + plain
        return SCRIPT_MAGIC + struct.pack("<I", len(out)) + zlib.compress(out, 9)
    return SEEDED_RANDOM + script


class Helper:
    def __init__(self, argv: list[str]) -> None:
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def call(self, op: int, payload: bytes = b"") -> bytes:
        assert self.p.stdin and self.p.stdout
        self.p.stdin.write(struct.pack("<IB", len(payload) + 1, op) + payload)
        self.p.stdin.flush()
        head = self.p.stdout.read(5)
        if len(head) < 5:
            raise RuntimeError(f"helper exited ({self.p.wait()})")
        n, status = struct.unpack("<IB", head)
        body = self.p.stdout.read(n - 1) if n > 1 else b""
        if status:
            raise RuntimeError(body.decode("utf-8", "replace"))
        return body

    def close(self) -> None:
        if self.p.stdin:
            self.p.stdin.close()
        self.p.wait()


def play(helper: Helper, boot: bytes, seconds: float, dump=None) -> dict:
    """One battle with every player on auto; the digest covers every update result in order."""
    bs = pb.BattleLib_Bootstrap.FromString(boot)
    for p in bs.players:
        p.enable_auto = True
    started = time.monotonic()
    bid = struct.unpack("<i", helper.call(ops.OP_INIT))[0]
    helper.call(ops.OP_BOOTSTRAP, struct.pack("<iB", bid, 0) + bs.SerializeToString())
    helper.call(ops.OP_BEGIN, struct.pack("<i", bid))
    boot_s = time.monotonic() - started
    players = [p.player_id for p in bs.players]

    def msg(pid: int, m: PM) -> None:
        helper.call(ops.OP_MESSAGE, struct.pack("<iB", bid, pid) + m.SerializeToString())

    for pid in players:
        msg(pid, PM(auto_battle=PM.AutoBattle(enabled=True)))
    h, buffers, t, winner, acked = hashlib.sha256(), 0, 0.0, None, set()
    t0 = time.monotonic()
    while t < seconds and winner is None:
        buf = helper.call(ops.OP_UPDATE, struct.pack("<iffiq", bid, TICK * SPEED, TICK, 0, NOW + int(t)))
        t += TICK * SPEED
        if not buf:
            continue
        buffers += 1
        h.update(struct.pack("<I", len(buf)) + buf)
        results = pb.BattleLib_UpdateResultList.FromString(buf)
        if dump:
            dump.write(f"--- t={t:.1f}\n{results}")
        for r in results.results:
            for e in r.encounters_started:
                if e not in acked:
                    acked.add(e)
                    for pid in players:
                        msg(pid, PM(cinematic_done=PM.CinematicDone(encounter_index=e)))
                        msg(pid, PM(encounter_transition_done=PM.EncounterTransitionDone(encounter_index=e)))
            if r.HasField("battle_ended"):
                winner = r.battle_ended.winning_team
    helper.call(ops.OP_SHUTDOWN, struct.pack("<i", bid))
    return {"digest": h.hexdigest()[:16], "buffers": buffers, "winner": winner, "t": round(t, 1),
            "boot_s": round(boot_s, 2), "play_s": round(time.monotonic() - t0, 2)}


def bootstrap_files(paths: list[Path], every: int) -> list[Path]:
    files = sorted(f for p in paths for f in ([p] if p.is_file() else p.rglob("*.bin")))
    return files[::every]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("bootstraps", nargs="+", type=Path)
    ap.add_argument("--engine", action="append", required=True, metavar="NAME=COMMAND")
    ap.add_argument("--runs", type=int, default=1)
    ap.add_argument("--seconds", type=float, default=300)
    ap.add_argument("--seeded-random", action="store_true")
    ap.add_argument("--every", type=int, default=1, help="take every K-th bootstrap (sorted by path)")
    ap.add_argument("--dump", type=Path)
    ap.add_argument("--gamedata", type=Path)
    a = ap.parse_args(argv)
    engines = dict(e.split("=", 1) for e in a.engine)
    gamedata = a.gamedata or load_settings().gamedata_json
    script = bytes(Gamedata(gamedata).raw["battleScript"])
    if a.seeded_random:
        script = seeded(script)
    files = bootstrap_files(a.bootstraps, a.every)
    if a.dump:
        a.dump.mkdir(parents=True, exist_ok=True)
    digests: dict[Path, dict[str, list[str]]] = {f: {} for f in files}
    for name, cmd in engines.items():
        for run in range(a.runs):
            for f in files:
                helper = Helper(list(ops.split_command(cmd)))
                label = f"{f.parent.name}/{f.stem}"
                try:
                    helper.call(ops.OP_SCRIPT, script)
                    dump = (a.dump / f"{f.parent.name}-{f.stem}.{name}.{run}.txt").open("w", encoding="utf-8") if a.dump else None
                    try:
                        r = play(helper, f.read_bytes(), a.seconds, dump)
                    finally:
                        if dump:
                            dump.close()
                except RuntimeError as e:
                    r = {"error": str(e)[:300]}
                finally:
                    helper.close()
                digests[f].setdefault(name, []).append(r.get("digest") or "error")
                print(json.dumps({"bootstrap": label, "engine": name, "run": run, **r}), flush=True)
    first = next(iter(engines))
    same = 0
    for f, by_engine in digests.items():
        row = {"bootstrap": f"{f.parent.name}/{f.stem}"}
        for name, ds in by_engine.items():
            row[f"{name}_runs_agree"] = len(set(ds)) == 1
            if name != first:
                row[f"{name}_matches_{first}"] = bool(set(ds) & set(by_engine.get(first, [])))
        same += all(v for k, v in row.items() if k != "bootstrap")
        print(json.dumps(row), flush=True)
    print(json.dumps({"bootstraps": len(files), "all_agree": same}), flush=True)
    return 0 if same == len(files) else 1


if __name__ == "__main__":
    sys.exit(main())
