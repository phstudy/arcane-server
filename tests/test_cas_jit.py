"""native/cas_jit, the battle engine helper, through the battle server's EngineProcess, with the synthetic test engine
(native/cas_jit/guest/test_engine.c: no game code). The helper's own unit tests (loader, guest C library, the test
engine run natively and in the JIT) are cas_jit_tests (native/cas_jit/build.py test).

Runs on every CI platform: same bootstrap twice with a fixed clock gives byte-identical output; guest errors come
back as errors that name their cause."""

from __future__ import annotations

import importlib.util
import re
import struct
import subprocess

import pytest

from arcane_server.battle_host import host as bh
from arcane_server.battle_server import engine as eng
from arcane_server.battle_server.engine import EngineCommand, EngineError, EngineProcess
from arcane_server.config import PROJECT_ROOT

CAS_JIT = PROJECT_ROOT / "native" / "cas_jit"
SCRIPT = bytes(range(256)) * 20


def test_the_op_numbers_match_the_helper():
    """engine.py's OP_* equal protocol.h's enum, in order."""
    text = (CAS_JIT / "src" / "protocol.h").read_text(encoding="utf-8")
    body = re.search(r"enum Op : u8 \{(.*?)\};", text, re.S).group(1)
    names = [n.strip() for n in body.replace("\n", " ").split(",") if n.strip()]
    assert names[0] == "OP_VERSION = 1"
    numbers = {n.split("=")[0].strip(): i for i, n in enumerate(names, start=1)}
    assert numbers == {name: getattr(eng, name) for name in numbers}
    assert sorted(numbers.values()) == list(range(1, 14))


def test_build_names_platforms_as_the_battle_host_does(monkeypatch):
    spec = importlib.util.spec_from_file_location("cas_jit_build", CAS_JIT / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    for system in ("Linux", "Darwin", "Windows"):
        monkeypatch.setattr(build.platform, "system", lambda s=system: s)
        for machine in ("x86_64", "AMD64", "arm64", "aarch64"):
            assert build.platform_name(machine) == bh.platform_name((system, machine))


async def _engine(cas_jit, *flags: str) -> EngineProcess:
    p = EngineProcess(EngineCommand((str(cas_jit.helper), *flags, str(cas_jit.test_engine))), max_battles=8)
    await p.start(SCRIPT)
    return p


async def _battle(p: EngineProcess, boot: bytes = b"2 units") -> list[bytes]:
    """One battle through every op: its outputs in order."""
    out = [struct.pack("<i", await p.version())]
    bid = await p.init()
    await p.bootstrap(bid, boot)
    await p.begin(bid)
    await p.message(bid, 1, b"auto on")
    await p.set_value(bid, 3, 1234)
    for i in range(9):
        out.append(await p.update(bid, 0.4, 0.1, 1_700_000_000 + i))
    await p.forfeit(bid, 2)
    out.append(await p.update(bid, 0.4, 0.1, 1_700_000_100))
    out.append(await p.catch_up(bid))
    out.append(struct.pack("<?I", await p.is_v2(bid), await p.total_mem(bid)))
    await p.shutdown(bid)
    return out


async def test_a_battle_through_every_op(cas_jit):
    p = await _engine(cas_jit, "--fixed-time", "1700000000")
    try:
        out = await _battle(p)
    finally:
        await p.close()
    assert struct.unpack("<i", out[0])[0] == 7001  # the engine's constructor ran
    updates = out[1:11]
    assert b"" in updates and updates[0].startswith(b"now=1700000000 dt=400 udt=100")  # empty results come back too
    assert out[11].startswith(b"bootstrap script=5120 boot=7 units=2|live  |  -42|beef\n")
    assert out[11].endswith(updates[-1])
    assert struct.unpack("<?I", out[12])[0] is True


async def test_same_bootstrap_twice_with_a_fixed_clock_is_byte_identical(cas_jit):
    """The engine seeds its randomness from the clock and a heap address; cas_jit's clock is fixed and its allocator
    deterministic, so two runs agree byte for byte (and another clock gives another battle)."""
    runs = []
    for fixed in ("1700000000", "1700000000", "1700000001"):
        p = await _engine(cas_jit, "--fixed-time", fixed)
        try:
            runs.append(await _battle(p))
        finally:
            await p.close()
    assert runs[0] == runs[1]
    assert runs[0] != runs[2]


async def test_a_battle_the_engine_rejects_is_an_error_and_the_helper_goes_on(cas_jit):
    p = await _engine(cas_jit)
    try:
        bid = await p.init()
        with pytest.raises(EngineError, match=r"bootstrap rejected: +bad squad \(code 55\)"):
            await p.bootstrap(bid, b"fail: bad squad")
        bid2 = await p.init()
        await p.bootstrap(bid2, b"big: the guest heap grows past its first chunks")
        await p.begin(bid2)
        assert (await p.update(bid2, 0.4, 0.1, 5)).startswith(b"now=5 ")
    finally:
        await p.close()


@pytest.mark.parametrize("message, error", [
    (b"missing", "cas_jit: the engine called cas_jit_test_missing_import, which cas_jit's guest C library"),
    (b"fault", "cas_jit: guest memory fault: 4 bytes at 0x10 (write"),
    (b"abort", "cas_jit: engine abort: abort()"),
])
async def test_a_guest_error_names_its_cause_and_ends_the_helper(cas_jit, message, error):
    p = await _engine(cas_jit)
    try:
        bid = await p.init()
        await p.bootstrap(bid, b"1")
        with pytest.raises(EngineError) as e:
            await p.message(bid, 1, message)
        assert str(e.value).startswith(error)
        with pytest.raises(EngineError, match=r"engine process (is not running|died \(exit 4\))"):
            await p.init()
        assert not p.alive
    finally:
        await p.close()


def test_check_loads_the_engine_and_lists_what_the_guest_library_lacks(cas_jit):
    r = subprocess.run([str(cas_jit.helper), "--check", str(cas_jit.test_engine)], capture_output=True, text=True, encoding="utf-8",
                       timeout=60)
    assert r.returncode == 0
    assert r.stdout.splitlines() == ["engine version 7001", "not in the guest C library: cas_jit_test_missing_import"]


def test_a_file_that_is_not_an_engine_is_refused(cas_jit, tmp_path):
    bad = tmp_path / "libcas-battle.so"
    header = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + struct.pack("<HHIQQQIHHHHHH", 3, 183, 1, 0, 64, 0, 0, 64, 56, 1, 0, 0, 0)
    bad.write_bytes(header)  # one program header announced, none there
    r = subprocess.run([str(cas_jit.helper), "--check", str(bad)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 65 and "truncated ELF file" in r.stderr
