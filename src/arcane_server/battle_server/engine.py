"""Client for native/cas_jit: the client's battle engine (libcas-battle.so) in a helper process.

The helper runs the engine library's arm64 code in a JIT on any host (tools/battle_host.py setup puts the library in
var/battle_host/). The protocol is a request/response pipe (native/cas_jit/src/protocol.h; a test keeps the op
numbers below equal to it), so one EngineProcess serialises its calls; the battle server spreads battles over several
processes. The helper's error output (a guest error it also answers with) goes to this process's stderr. Where the
library runs natively (an arm64 Android device), native_host.py serves the same protocol (EngineCommand `native:`).
"""

from __future__ import annotations

import asyncio
import os
import shlex
import struct
import sys
from dataclasses import dataclass

from arcane_server.battle_host import host as battle_host

OP_VERSION, OP_SCRIPT, OP_INIT, OP_BOOTSTRAP, OP_BEGIN, OP_MESSAGE, OP_FORFEIT, OP_UPDATE = range(1, 9)
OP_CATCHUP, OP_SETVALUE, OP_SHUTDOWN, OP_ISV2, OP_MEM = range(9, 14)

NATIVE = "native:"  # EngineCommand.from_setting: the engine library loaded by native_host.py


def split_command(value: str, windows: bool = os.name == "nt") -> tuple[str, ...]:
    """A command line's words: as a POSIX shell splits them, or on Windows with its backslashes kept (paths like
    C:\\x\\cas_jit.exe; a POSIX split takes each backslash for an escape and drops it), quotes around a word removed."""
    if not windows:
        return tuple(shlex.split(value))
    return tuple(w[1:-1] if len(w) >= 2 and w[0] == w[-1] and w[0] in "\"'" else w for w in shlex.split(value, posix=False))


class EngineError(Exception):
    """The engine reported a fatal error for a battle (or the helper process died)."""


@dataclass(frozen=True)
class EngineCommand:
    """How to start the helper: argv, e.g. <cas_jit> <var/battle_host/libcas-battle.so>."""

    argv: tuple[str, ...]

    @classmethod
    def from_setting(cls, value: str) -> EngineCommand:
        """Settings.engine_cmd (ARCANE_ENGINE_CMD): shell words; `native:<libcas-battle.so>`: the engine loaded as is
        by this Python (native_host.py, where the library runs natively: an arm64 Android device); empty: the battle
        host in var/battle_host/."""
        if value.startswith(NATIVE):
            return cls((sys.executable, "-m", "arcane_server.battle_server.native_host", value[len(NATIVE):]))
        if value:
            return cls(split_command(value))
        return cls(battle_host.BattleHost(battle_host.DEFAULT_ROOT).engine_argv())

    def problems(self) -> list[str]:
        """Missing files of the command (checked at startup)."""
        missing = [a for i, a in enumerate(self.argv)
                   if not battle_host.program_found(a) and (i == 0 or os.path.isabs(a))]
        return [f"engine helper missing: {a} (tools/battle_host.py setup --apk <APK> sets up the battle host)"
                for a in missing]


class EngineProcess:
    """One helper process; it can host many battles (engine battle ids are per process)."""

    def __init__(self, command: EngineCommand, max_battles: int = 64) -> None:
        self.command = command
        self.max_battles = max_battles
        self._proc: asyncio.subprocess.Process | None = None
        self._lock = asyncio.Lock()
        self._script: bytes | None = None

    async def start(self, script: bytes) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            *self.command.argv, str(self.max_battles),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        )
        self._script = script
        await self._call(OP_SCRIPT, script)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def close(self) -> None:
        if self._proc is None:
            return
        if self._proc.stdin:
            self._proc.stdin.close()
        try:
            await asyncio.wait_for(self._proc.wait(), 5)
        except TimeoutError:
            self._proc.kill()
            await self._proc.wait()

    async def _call(self, op: int, payload: bytes = b"") -> bytes:
        async with self._lock:
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None or proc.returncode is not None:
                raise EngineError("engine process is not running")
            proc.stdin.write(struct.pack("<IB", len(payload) + 1, op) + payload)
            try:
                await proc.stdin.drain()
                head = await proc.stdout.readexactly(5)
                n, status = struct.unpack("<IB", head)
                body = await proc.stdout.readexactly(n - 1) if n > 1 else b""
            except (asyncio.IncompleteReadError, ConnectionError) as e:
                try:  # its output ended: it is exiting; wait for its exit code (bounded: a stuck one is killed)
                    await asyncio.wait_for(proc.wait(), 5)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
                raise EngineError(f"engine process died (exit {proc.returncode})") from e
        if status:
            raise EngineError(body.decode("utf-8", "replace"))
        return body

    async def version(self) -> int:
        return struct.unpack("<i", await self._call(OP_VERSION))[0]

    async def init(self) -> int:
        return struct.unpack("<i", await self._call(OP_INIT))[0]

    async def bootstrap(self, battle: int, bootstrap: bytes, debug: bool = False) -> None:
        await self._call(OP_BOOTSTRAP, struct.pack("<iB", battle, debug) + bootstrap)

    async def begin(self, battle: int) -> None:
        await self._call(OP_BEGIN, struct.pack("<i", battle))

    async def message(self, battle: int, player: int, msg: bytes) -> None:
        await self._call(OP_MESSAGE, struct.pack("<iB", battle, player) + msg)

    async def forfeit(self, battle: int, player: int) -> None:
        await self._call(OP_FORFEIT, struct.pack("<iB", battle, player))

    async def update(self, battle: int, dt: float, unscaled_dt: float, now: int, flags: int = 0) -> bytes:
        """Advance the battle; returns the update result buffer (serialized BattleLib_UpdateResult, may be empty)."""
        return await self._call(OP_UPDATE, struct.pack("<iffiq", battle, dt, unscaled_dt, flags, now))

    async def catch_up(self, battle: int) -> bytes:
        return await self._call(OP_CATCHUP, struct.pack("<i", battle))

    async def set_value(self, battle: int, key: int, value: int) -> None:
        await self._call(OP_SETVALUE, struct.pack("<iiq", battle, key, value))

    async def shutdown(self, battle: int) -> None:
        await self._call(OP_SHUTDOWN, struct.pack("<i", battle))

    async def is_v2(self, battle: int) -> bool:
        return bool((await self._call(OP_ISV2, struct.pack("<i", battle)))[0])

    async def total_mem(self, battle: int) -> int:
        return struct.unpack("<I", await self._call(OP_MEM, struct.pack("<i", battle)))[0]
