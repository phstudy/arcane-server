"""native_host.py: the engine protocol served from an engine library loaded with ctypes (arm64 Android), driven by
engine.EngineProcess through the `native:` engine command. A fake engine library stands in for libcas-battle.so: it
is built from C here with the engine's own signatures (integers and floats interleaved as the real ones are), so the
test exercises the real argument passing, buffers and fatal errors, not a Python double."""

from __future__ import annotations

import shutil
import subprocess
import sys

import pytest

from arcane_server.battle_server.engine import NATIVE, EngineCommand, EngineError, EngineProcess

FAKE_ENGINE = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static char out[256];
static int max_instances, booted_len, fatal;
int Battle_GetVersion(void) { return 42; }
void Battle_SetMaxInstances(int n) { max_instances = n; }
int Battle_Init(int32_t *id) { *id = 3; return 1; }
void Battle_Bootstrap(int bid, const char *script, uint64_t slen, const char *boot, uint64_t blen, int debug) {
    booted_len = (int)(slen * 1000 + blen * 10 + debug);
}
void Battle_Begin(int bid) { fatal = bid == 99; }
void Battle_HandlePlayerMessage(int bid, int player, const char *msg, int zero, uint64_t len) {
    snprintf(out, sizeof out, "msg %d %d %.*s", bid, player, (int)len, msg);
}
void Battle_HandlePlayerForfeit(int bid, int player) {}
void Battle_UpdateWithFlags(int bid, float dt, float udt, uint32_t flags, int64_t now) {
    snprintf(out, sizeof out, "update %d %.3f %.3f %u %lld max=%d boot=%d", bid, dt, udt, flags, (long long)now,
             max_instances, booted_len);
}
const char *Battle_GetUpdateResultBuffer(int bid, uint64_t *len) { *len = strlen(out); return out; }
const char *Battle_GetCatchUpBuffer(int bid, uint64_t *len) { *len = 0; return 0; }
void Battle_FinishedReadingBuffer(int bid) {}
void Battle_SetBattleValue(int bid, uint32_t key, int64_t value) {}
void Battle_Shutdown(int bid) {}
int Battle_IsV2(int bid) { return 1; }
uint32_t Battle_GetTotalMem(int bid) { return 1234; }
int Battle_HadFatalError(int bid) { return fatal && bid == 99; }
const char *Battle_GetLastFatalError(int bid) { return "boom"; }
"""


@pytest.fixture(scope="module")
def fake_engine(tmp_path_factory):
    cc = shutil.which("cc")
    if cc is None or sys.platform == "win32":  # the engine library is an ELF one (arm64 Android): a POSIX host's cc
        pytest.skip("needs a POSIX C compiler for the fake engine library")
    d = tmp_path_factory.mktemp("fake_engine")
    (d / "fake.c").write_text(FAKE_ENGINE, encoding="utf-8")
    lib = d / "libfake.so"
    subprocess.run([cc, "-shared", "-fPIC", "-o", str(lib), str(d / "fake.c")], check=True)
    return lib


def test_a_native_engine_command_runs_the_library_in_this_python(tmp_path):
    lib = tmp_path / "lib" / "libcas-battle.so"
    cmd = EngineCommand.from_setting(f"{NATIVE}{lib}")
    assert cmd.argv == (sys.executable, "-m", "arcane_server.battle_server.native_host", str(lib))
    assert [str(lib) in p for p in cmd.problems()] == [True]  # the library missing; this Python is there
    lib.parent.mkdir()
    lib.write_bytes(b"")
    assert cmd.problems() == []


async def test_the_native_host_serves_the_engine_protocol(fake_engine):
    """Every call reaches the library with its arguments (floats in float registers, after the integers), buffers
    come back, and an engine fatal error is an EngineError while the process keeps serving."""
    engine = EngineProcess(EngineCommand.from_setting(f"{NATIVE}{fake_engine}"), max_battles=5)
    await engine.start(b"S" * 7)
    try:
        assert await engine.version() == 42
        assert await engine.init() == 3
        await engine.bootstrap(3, b"BOOT", debug=True)
        await engine.begin(3)
        got = (await engine.update(3, 0.05, 0.1, 1_700_000_000_123, flags=2)).decode()
        assert got == "update 3 0.050 0.100 2 1700000000123 max=5 boot=7041"
        await engine.message(3, 1, b"hi")
        assert (await engine.update(3, 0, 0, 0)).decode().startswith("update 3 0.000")
        assert await engine.catch_up(3) == b""
        assert await engine.is_v2(3) and await engine.total_mem(3) == 1234
        with pytest.raises(EngineError, match="boom"):
            await engine.begin(99)
        assert await engine.version() == 42  # still serving
        await engine.shutdown(3)
    finally:
        await engine.close()
