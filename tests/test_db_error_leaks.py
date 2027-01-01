"""A database connection string must never reach output, logs, tracebacks or
the uploaded crawl results. Every connection string here is made up."""

from __future__ import annotations

import importlib.util
import logging
import traceback
from pathlib import Path

import pytest
import yaml

import fpt.cli as cli_module
from fpt import db

ROOT = Path(__file__).resolve().parents[1]
SECRET = "Fake%Secret"
# Each one makes libpq quote part of the string in its complaint.
BAD_URLS = [
    f"postgresql://fakeuser:{SECRET}@db.invalid:5432/fakedb",
    "postgresql://fakeuser:Fake/Secret@db.invalid:5432/fakedb",
    "postgresql://fakeuser:FakeSecret@db.invalid:Fake-port/fakedb",
    "fakeuser:FakeSecret@db.invalid/fakedb",
]
FRAGMENTS = ("fakeuser", "Fake%", "Fake/", "FakeSecret", "Secret", "Fake-port", "fakedb")


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _clean(text: str) -> None:
    for fragment in FRAGMENTS:
        assert fragment not in text, text


@pytest.fixture(params=BAD_URLS, ids=["bare-percent", "slash", "bad-port", "no-scheme"])
def bad_url(request, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", request.param)
    monkeypatch.setattr(cli_module, "crawl_stores", lambda *a, **k: [])  # no store is asked
    monkeypatch.setenv("EXPORT_STORAGE_BACKEND", "local")
    return request.param


def test_the_connection_error_and_its_traceback_say_nothing(bad_url):
    with pytest.raises(db.DatabaseUnavailable) as caught:
        with db.connect():
            pass
    _clean(str(caught.value))
    _clean("".join(traceback.format_exception(caught.value)))
    assert "DATABASE_UNAVAILABLE" in str(caught.value)
    assert "ProgrammingError" in str(caught.value) or "OperationalError" in str(caught.value)


@pytest.mark.parametrize(
    "command",
    [["tick"], ["tick", "--only", "penn"], ["export"], ["backfill-categories"], ["private-deals"]],
    ids=["tick", "leg", "export", "backfill", "private"],
)
def test_no_command_prints_or_logs_it(bad_url, command, capsys, caplog):
    with caplog.at_level(logging.DEBUG):
        cli_module.main(command)
    out = capsys.readouterr()
    text = out.out + out.err + caplog.text
    _clean(text)
    assert "DATABASE_UNAVAILABLE" in text


def test_migrate_does_not_print_it(bad_url, capsys):
    migrate = _load("migrate")
    assert migrate.main([]) == 1
    out = capsys.readouterr()
    _clean(out.out + out.err)
    assert "DATABASE_UNAVAILABLE" in out.err


def test_only_the_store_results_are_uploaded(tmp_path):
    report = _load("crawl_report")
    tick = tmp_path / "tick.json"
    tick.write_text(
        '{"results": {"ok": ["penn"]}, "db": "x", "observations": [{"a": 1}], "error": "y"}',
        encoding="utf-8",
    )
    assert report.main(["extract", str(tick), str(tmp_path / "results.json")]) == 0
    assert (tmp_path / "results.json").read_text(encoding="utf-8") == '{"results": {"ok": ["penn"]}}\n'
    tick.write_text('{"results": {', encoding="utf-8")
    assert report.main(["extract", str(tick), str(tmp_path / "cut.json")]) == 0
    assert not (tmp_path / "cut.json").exists()

    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "crawl.yml").read_text(encoding="utf-8"))["jobs"]
    steps = jobs["crawl"]["steps"]
    uploads = [s["with"]["path"] for s in steps if "upload-artifact" in s.get("uses", "")]
    assert uploads == ["${{ runner.temp }}/results.json"]
    keep = next(s for s in steps if "crawl_report.py extract" in s.get("run", ""))
    assert keep["if"] == "always()"
