"""The engine host for an arm64 Android device: the client's battle engine (libcas-battle.so, an arm64 Android
library) loaded into this Python process with ctypes, serving the engine protocol on stdin / stdout like cas_jit
(native/cas_jit/src/protocol.h; engine.py is the other side). Where the engine runs as is (the offline app on the
phone), this replaces cas_jit, and it updates with the server.

    python -m arcane_server.battle_server.native_host ENGINE.so [MAX_BATTLES]

The engine's functions take integers and pointers in x0..x7 and floats in s0..s7 (AAPCS64 fills the two register
files separately), so each call declares its integer arguments as 64-bit and its float arguments as floats, in that
order, as cas_jit's Machine.call does. An engine fatal error is answered with status 1 and its message; the process
keeps serving. A crash of the engine ends this process only (the battle server sees its exit). Nothing pins the
clock: a battle's script seeds its randomness (seeding.py).
"""

from __future__ import annotations

import ctypes
import struct
import sys
from typing import Any, BinaryIO

from arcane_server.battle_server.engine import (
    OP_BEGIN, OP_BOOTSTRAP, OP_CATCHUP, OP_FORFEIT, OP_INIT, OP_ISV2, OP_MEM, OP_MESSAGE, OP_SCRIPT, OP_SETVALUE,
    OP_SHUTDOWN, OP_UPDATE, OP_VERSION,
)

U64, F32 = ctypes.c_uint64, ctypes.c_float


class Engine:
    """The engine library loaded in this process; `call` passes integers as 64-bit and floats as floats."""

    def __init__(self, path: str) -> None:
        self.lib = ctypes.CDLL(path)
        self._fns: dict[tuple[str, int, int], Any] = {}

    def call(self, name: str, *ints: int, floats: tuple[float, ...] = ()) -> int:
        key = (name, len(ints), len(floats))
        fn = self._fns.get(key)
        if fn is None:
            proto = ctypes.CFUNCTYPE(U64, *([U64] * len(ints) + [F32] * len(floats)))
            fn = proto((name, self.lib))
            self._fns[key] = fn
        return fn(*(i & 0xFFFFFFFFFFFFFFFF for i in ints), *floats)


class Server:
    """The engine protocol (protocol.h) over a pipe: a request is <u32 n><u8 op><payload>, a reply <u32 n><u8 status><body>."""

    def __init__(self, engine: Engine, inp: BinaryIO, out: BinaryIO) -> None:
        self.e, self.inp, self.out = engine, inp, out
        self.script: ctypes.Array | None = None
        self.out_len = ctypes.c_uint64()
        self.out_id = ctypes.c_int32()

    def reply(self, status: int, payload: bytes = b"") -> None:
        self.out.write(struct.pack("<IB", len(payload) + 1, status) + payload)
        self.out.flush()

    def fatal(self, bid: int) -> bool:
        if not self.e.call("Battle_HadFatalError", bid) & 0xFF:
            return False
        p = self.e.call("Battle_GetLastFatalError", bid)
        self.reply(1, ctypes.string_at(p) if p else b"fatal error")
        return True

    def ok_unless_fatal(self, bid: int) -> None:
        if not self.fatal(bid):
            self.reply(0)

    def reply_buffer(self, bid: int, getter: str) -> None:
        """Get*Buffer locks the battle until FinishedReadingBuffer: no other Battle_* call in between."""
        if self.fatal(bid):
            return
        p = self.e.call(getter, bid, ctypes.addressof(self.out_len))
        self.reply(0, ctypes.string_at(p, self.out_len.value) if p else b"")
        self.e.call("Battle_FinishedReadingBuffer", bid)

    def run(self, max_battles: int) -> int:
        self.e.call("Battle_SetMaxInstances", max_battles)
        while True:
            head = self.inp.read(4)
            if len(head) < 4:
                return 0
            (n,) = struct.unpack("<I", head)
            if n == 0:
                return 3
            buf = self.inp.read(n)
            if len(buf) < n:
                return 0
            self.handle(buf[0], buf[1:])

    def handle(self, op: int, p: bytes) -> None:
        e = self.e
        bid = struct.unpack_from("<I", p)[0] if len(p) >= 4 else 0
        if op == OP_VERSION:
            self.reply(0, struct.pack("<i", ctypes.c_int32(e.call("Battle_GetVersion")).value))
        elif op == OP_SCRIPT:
            self.script = ctypes.create_string_buffer(p, len(p))  # kept: every bootstrap uses it
            self.reply(0)
        elif op == OP_INIT:
            if not e.call("Battle_Init", ctypes.addressof(self.out_id)) & 0xFF:
                self.reply(1, b"init failed")
            else:
                self.reply(0, struct.pack("<i", self.out_id.value))
        elif op == OP_BOOTSTRAP:
            if self.script is None:
                self.reply(1, b"no script")
                return
            boot = ctypes.create_string_buffer(p[5:], len(p) - 5)
            e.call("Battle_Bootstrap", bid, ctypes.addressof(self.script), len(self.script), ctypes.addressof(boot),
                   len(p) - 5, p[4] != 0)
            self.ok_unless_fatal(bid)
        elif op == OP_BEGIN:
            e.call("Battle_Begin", bid)
            self.ok_unless_fatal(bid)
        elif op == OP_MESSAGE:
            msg = ctypes.create_string_buffer(p[5:], len(p) - 5)
            e.call("Battle_HandlePlayerMessage", bid, p[4], ctypes.addressof(msg), 0, len(p) - 5)
            self.ok_unless_fatal(bid)
        elif op == OP_FORFEIT:
            e.call("Battle_HandlePlayerForfeit", bid, p[4])
            self.ok_unless_fatal(bid)
        elif op == OP_UPDATE:
            _, dt, udt, flags, now = struct.unpack("<iffiq", p[:24])
            e.call("Battle_UpdateWithFlags", bid, flags & 0xFFFFFFFF, now, floats=(dt, udt))
            self.reply_buffer(bid, "Battle_GetUpdateResultBuffer")
        elif op == OP_CATCHUP:
            self.reply_buffer(bid, "Battle_GetCatchUpBuffer")
        elif op == OP_SETVALUE:
            key, value = struct.unpack_from("<iq", p, 4)
            e.call("Battle_SetBattleValue", bid, key & 0xFFFFFFFF, value)
            self.ok_unless_fatal(bid)
        elif op == OP_SHUTDOWN:
            e.call("Battle_Shutdown", bid)
            self.reply(0)
        elif op == OP_ISV2:
            self.reply(0, bytes([e.call("Battle_IsV2", bid) & 0xFF]))
        elif op == OP_MEM:
            self.reply(0, struct.pack("<I", e.call("Battle_GetTotalMem", bid) & 0xFFFFFFFF))
        else:
            self.reply(1, b"bad op")


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: python -m arcane_server.battle_server.native_host ENGINE.so [MAX_BATTLES]", file=sys.stderr)
        return 1
    return Server(Engine(argv[0]), sys.stdin.buffer, sys.stdout.buffer).run(int(argv[1]) if len(argv) > 1 else 64)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
