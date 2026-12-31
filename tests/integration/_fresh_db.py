"""A private, throwaway database per test, for tests that must COMMIT.

The shared `db` fixture (conftest.py) rolls everything back, so it cannot show
what survives a killed run. Needs DATABASE_URL to point at a throwaway server
whose role may CREATE DATABASE.
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

_ROOT = Path(__file__).resolve().parents[2]
RESOLVER = lambda host: ["93.184.216.34"]  # noqa: E731


def _with_dbname(url: str, name: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{name}"))


@pytest.fixture(scope="module")
def template_db():
    base = os.environ.get("DATABASE_URL")
    if not base:
        pytest.skip("DATABASE_URL not set")
    name = f"fpt_tpl_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}"')
    try:
        subprocess.run(
            [sys.executable, str(_ROOT / "deploy" / "migrate.py")],
            env={**os.environ, "DATABASE_URL": _with_dbname(base, name)},
            check=True,
            capture_output=True,
        )
        yield base, name
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture()
def fresh_db(template_db, monkeypatch):
    """Yields an autocommit "observer" connection to a new database, and points
    DATABASE_URL at it so `fpt.db.connect()` commits there for real."""
    base, template = template_db
    name = f"fpt_t_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    url = _with_dbname(base, name)
    monkeypatch.setenv("DATABASE_URL", url)
    observer = psycopg.connect(url, autocommit=True)
    try:
        yield observer
    finally:
        observer.close()
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
