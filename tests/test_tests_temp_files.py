"""Test helpers never leave files behind in /tmp: it is a tmpfs on the test machines (RAM), and per-call temporary
directories that were never removed (tempfile.mkdtemp in conftest helpers) grew to gigabytes and got test workers
killed for memory."""

from __future__ import annotations

import re
from pathlib import Path

TESTS = Path(__file__).parent


def test_tests_make_no_temporary_directories_that_outlive_them():
    bad = [f"{p.name}:{i}" for p in sorted(TESTS.glob("*.py")) if p.name != Path(__file__).name
           for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
           if re.search(r"\b(mkdtemp|mkstemp)\(|NamedTemporaryFile\([^)]*delete\s*=\s*False", line)]
    assert not bad, (f"temporary files no one removes: {bad}. Use pytest's tmp_path / tmp_path_factory in a test or "
                     "fixture, or conftest.scratch_dir(prefix) in a helper (one directory per test process, removed "
                     "when it exits)")
