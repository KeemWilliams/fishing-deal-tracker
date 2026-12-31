"""The CI guard itself: with FPT_FAIL_ON_SKIP=1 a skip turns the run red, and an
expected failure does not."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize(("body", "fail_on_skip", "expected_exit"), [
    ("pytest.skip('no database')", "1", 1),
    ("pytest.importorskip('no_such_module_xyz')", "1", 1),
    ("pytest.skip('no database')", "0", 0),
    ("pytest.xfail('known fault')", "1", 0),
])
def test_skip_guard(tmp_path, body, fail_on_skip, expected_exit):
    shutil.copy(Path(__file__).parent / "conftest.py", tmp_path / "conftest.py")
    (tmp_path / "test_sample.py").write_text(
        f"import pytest\n\ndef test_ok():\n    pass\n\ndef test_sample():\n    {body}\n",
        encoding="utf-8")
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path),
         "--rootdir", str(tmp_path)],
        env={**os.environ, "FPT_FAIL_ON_SKIP": fail_on_skip, "PYTHONDONTWRITEBYTECODE": "1"},
        cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode == expected_exit, run.stdout + run.stderr
