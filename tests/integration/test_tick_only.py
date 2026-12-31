"""`tick --only <slug>`: one matrix leg crawls one store and never runs the
global deal sweep. Offline: fixtures manifest, fake DNS, throwaway Postgres."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

import fpt.cli as cli_module
import fpt.fetch.url_safety as url_safety_module
from fpt.fetch.fixture_fetcher import ClockedFixtureFetcher

from ._fresh_db import RESOLVER, fresh_db, template_db  # noqa: F401

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sportsmans_warehouse"
_CLEARANCE_URL = "https://www.sportsmans.com/deals-clearance/fishing-clearance/c/cat101209?pageSize=100"
_NOW = "2026-12-31T12:00:00+00:00"


@pytest.fixture()
def offline(monkeypatch, tmp_path):
    """A manifest for main(), with fetches and sweeps recorded."""
    robots = tmp_path / "robots.txt"
    robots.write_bytes(b"User-agent: *\nDisallow:\n")  # a 404 robots.txt fails closed
    manifest = tmp_path / "manifest.json"

    def write_manifest(page: str) -> None:
        manifest.write_text(
            json.dumps({
                "https://www.sportsmans.com/robots.txt": str(robots),
                _CLEARANCE_URL: str(_FIXTURES / page),
            }),
            encoding="utf-8",
        )

    write_manifest("clearance_last_page.html")
    monkeypatch.setattr(url_safety_module, "default_resolver", RESOLVER)
    monkeypatch.setattr(cli_module.time, "sleep", lambda s: None)

    urls: list[str] = []
    real_fetch = ClockedFixtureFetcher.fetch

    def recording_fetch(self, request, *args):
        urls.append(request.url)
        return real_fetch(self, request, *args)

    monkeypatch.setattr(ClockedFixtureFetcher, "fetch", recording_fetch)

    sweeps: list[object] = []
    real_sweep = cli_module.sweep_deals

    def recording_sweep(conn, now):
        sweeps.append(now)
        return real_sweep(conn, now)

    monkeypatch.setattr(cli_module, "sweep_deals", recording_sweep)

    class Offline:
        fetched = urls
        swept = sweeps
        serve = staticmethod(write_manifest)

        def tick(self, *extra: str) -> int:
            return cli_module.main(
                ["tick", "--fixtures-manifest", str(manifest), "--now", _NOW, *extra]
            )

    return Offline()


def test_only_crawls_one_store_and_does_not_sweep(fresh_db, offline, capsys):  # noqa: F811
    assert offline.tick("--only", "sportsmans_warehouse") == 0

    summary = json.loads(capsys.readouterr().out)
    assert [r["slug"] for r in summary["retailers"]] == ["sportsmans_warehouse"]
    assert summary["db"].startswith("connected")
    assert summary["deals_swept"] is None
    assert offline.swept == []
    assert _CLEARANCE_URL in offline.fetched
    assert {urlsplit(u).hostname for u in offline.fetched} == {"www.sportsmans.com"}
    assert fresh_db.execute("SELECT count(*) FROM discovery_hits").fetchone()[0] > 0


def test_full_tick_still_crawls_every_enabled_store_and_sweeps(fresh_db, offline, capsys):  # noqa: F811
    assert offline.tick() == 0

    summary = json.loads(capsys.readouterr().out)
    enabled = {r["slug"] for r in cli_module._enabled_retailers()}
    assert len(enabled) > 1
    assert sorted(r["slug"] for r in summary["retailers"]) == sorted(enabled)
    assert len(offline.swept) == 1
    assert summary["deals_swept"] is not None


@pytest.mark.parametrize("slug", ["sportsman_warehouse", "dicks", ""])
def test_only_unknown_or_disabled_store_fails_and_writes_nothing(
    fresh_db, offline, capsys, slug  # noqa: F811
):
    assert offline.tick("--only", slug) == 1

    error = json.loads(capsys.readouterr().out)["error"]
    assert error["code"] == "UNKNOWN_OR_DISABLED_STORE"
    assert repr(slug) in error["message"]
    assert offline.fetched == []
    assert offline.swept == []
    assert fresh_db.execute("SELECT count(*) FROM discovery_hits").fetchone()[0] == 0


@pytest.mark.parametrize("breakage", ["no_database_url", "missing_table"])
def test_only_without_a_usable_database_fails(
    fresh_db, offline, capsys, monkeypatch, breakage  # noqa: F811
):
    if breakage == "no_database_url":
        monkeypatch.delenv("DATABASE_URL")
    else:
        fresh_db.execute("DROP TABLE price_observations CASCADE")

    assert offline.tick("--only", "sportsmans_warehouse") == 1

    summary = json.loads(capsys.readouterr().out)
    assert summary["error"]["code"] == "DB_NOT_CONNECTED"
    assert not summary["db"].startswith("connected")


def test_full_tick_without_a_database_still_exits_zero(offline, capsys, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert offline.tick() == 0

    summary = json.loads(capsys.readouterr().out)
    assert summary["db"].startswith("dry-run")
    assert "error" not in summary


@pytest.mark.parametrize(
    ("page", "outcome"), [("block_page.html", "BLOCKED"), ("empty_no_items.html", None)]
)
def test_only_connected_store_with_nothing_to_show_exits_zero(
    fresh_db, offline, capsys, page, outcome  # noqa: F811
):
    offline.serve(page)

    assert offline.tick("--only", "sportsmans_warehouse") == 0

    summary = json.loads(capsys.readouterr().out)
    assert summary["db"] == "connected: persisted 0 observation(s)"
    assert summary["deal_actions"] == []
    assert "error" not in summary
    if outcome:
        assert summary["retailers"][0]["pages"][0]["outcome"] == outcome


def test_store_without_a_retailers_row_fails_only_in_only_mode(fresh_db, offline, capsys):  # noqa: F811
    fresh_db.execute("UPDATE retailers SET slug = 'renamed' WHERE slug = 'sportsmans_warehouse'")

    assert offline.tick("--only", "sportsmans_warehouse") == 1

    summary = json.loads(capsys.readouterr().out)
    assert summary["error"]["code"] == "RETAILER_NOT_SEEDED"
    assert summary["db"].startswith("connected")

    assert offline.tick() == 0
    assert "error" not in json.loads(capsys.readouterr().out)
