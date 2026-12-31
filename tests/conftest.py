"""Ensure the `fpt` package is importable regardless of how pytest is invoked
(e.g. `pytest` from this directory vs. `python -m pytest` from the repo
root). Adds the package root (the parent of this `tests/` directory) to
`sys.path` once, at collection time.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(_PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(_PACKAGE_ROOT))


@pytest.fixture(autouse=True)
def _bot_contact(monkeypatch):
    """A crawl refuses to start without a contact address. Nothing is sent."""
    monkeypatch.setenv("FISHPRICEBOT_CONTACT", "bot-owner@example.com")


# --- Local-only saved pages --------------------------------------------------
# Real retailer pages are gitignored, so public CI does not have them. Tests
# marked `real_pages` are deselected there: not a skip, so the guard below
# still fails on every other kind of skip.

_REAL_PAGES = Path(__file__).resolve().parent / "fixtures" / "real_pages"


def pytest_collection_modifyitems(config, items):
    if _REAL_PAGES.is_dir():
        return
    local_only = [i for i in items if i.get_closest_marker("real_pages")]
    if local_only:
        config.hook.pytest_deselected(items=local_only)
        items[:] = [i for i in items if i not in local_only]


# --- CI guard: a skipped test is a failed run -------------------------------
# Set FPT_FAIL_ON_SKIP=1 (tests.yml does). Without it, an integration test that
# cannot reach Postgres skips and the run stays green. Expected failures
# (xfail) are reported by pytest as skips and are not counted here.

_skipped: list[str] = []


def pytest_runtest_logreport(report):
    if report.skipped and not hasattr(report, "wasxfail"):
        _skipped.append(report.nodeid)


def pytest_collectreport(report):
    if report.skipped:
        _skipped.append(report.nodeid)


def pytest_sessionfinish(session, exitstatus):
    if os.environ.get("FPT_FAIL_ON_SKIP") == "1" and _skipped and exitstatus in (0, 5):
        print(f"\nFPT_FAIL_ON_SKIP: {len(_skipped)} skipped: {', '.join(_skipped[:10])}")
        session.exitstatus = 1
