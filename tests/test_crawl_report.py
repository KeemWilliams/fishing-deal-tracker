"""Crawl legs, Retry-After, the run verdict and the workflow. No network."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

import fpt.cli as cli_module
from deploy import crawl_report as report_script
from deploy import list_crawlable_stores
from fpt import crawl_order

ROOT = Path(__file__).resolve().parent.parent
_NOW = datetime(2026, 12, 31, 12, 0, 0, tzinfo=timezone.utc)


def _legs(capsys) -> list[dict]:
    assert list_crawlable_stores.main() == 0
    return json.loads(capsys.readouterr().out)


def test_shopify_stores_share_one_leg_and_every_store_is_crawled_once(capsys):
    legs = {leg["name"]: leg for leg in _legs(capsys)}
    crawled = [slug for leg in legs.values() for slug in leg["stores"].split(",")]
    assert sorted(crawled) == sorted(r["slug"] for r in cli_module._enabled_retailers())
    shopify = legs["shopify"]["stores"].split(",")
    assert {"penn", "shimano", "gloomis", "fishermenssource", "rodlocker"} <= set(shopify)
    assert legs["sportsmans_warehouse"]["stores"] == "sportsmans_warehouse"
    assert legs["sportsmans_guide"]["stores"] == "sportsmans_guide"
    assert legs["shopify"]["gap_seconds"] >= 30


def test_groups_follow_the_config_not_a_list_of_names(monkeypatch, tmp_path, capsys):
    (tmp_path / "retailers.yaml").write_text(
        "retailers:\n"
        "  - {slug: newshop, adapter_slug: penn, enabled: true}\n"
        "  - {slug: html, adapter_slug: sportsmans_guide, enabled: true}\n"
        "  - {slug: other, adapter_slug: berkley, enabled: true}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(cli_module, "CONFIG_DIR", tmp_path)
    assert [(leg["name"], leg["stores"]) for leg in _legs(capsys)] == [
        ("shopify", "newshop,other"), ("html", "html"),
    ]


@pytest.mark.parametrize(
    ("value", "seconds"),
    [("120", 120.0), (" 0 ", 0.0), ("Thu, 31 Dec 2026 12:05:00 GMT", 300.0),
     ("Thu, 31 Dec 2026 11:00:00 GMT", 0.0), ("-5", None), ("soon", None), ("", None),
     (None, None), ("nan", None)],
)
def test_retry_after_is_seconds_or_a_date(value, seconds):
    assert crawl_order.parse_retry_after(value, _NOW) == seconds


def _tick(tmp_path: Path, name: str, **results) -> None:
    (tmp_path / f"{name}.json").write_text(json.dumps({"results": results}), encoding="utf-8")


def _stores(count: int) -> list[str]:
    return [f"s{i}" for i in range(count)]


def test_run_is_red_when_a_quarter_of_stores_were_not_read(tmp_path):
    _tick(tmp_path, "a", ok=["s0", "s1", "s2", "s3", "s4"], empty=["s5"], refused=["s6"])
    red, text = report_script.build_report(tmp_path, _stores(8))
    assert red  # s6 refused and s7 never reported: 2 of 8
    assert "Refused (1): s6" in text
    assert "Empty (1): s5" in text
    assert "OK (5): s0, s1, s2, s3, s4" in text
    assert "No result (1): s7" in text


def test_one_refusal_is_listed_but_the_run_stays_green(tmp_path):
    _tick(tmp_path, "a", ok=_stores(7), refused=["s7"])
    red, text = report_script.build_report(tmp_path, _stores(8))
    assert not red
    assert "Refused (1): s7" in text


def test_a_truncated_result_file_counts_as_missing(tmp_path):
    (tmp_path / "broken.json").write_text('{"results": {', encoding="utf-8")
    red, text = report_script.build_report(tmp_path, ["s0"])
    assert red
    assert "No result (1): s0" in text


def test_workflow_runs_legs_and_reports_without_blocking_the_publish():
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "crawl.yml").read_text(encoding="utf-8"))["jobs"]
    crawl = jobs["crawl"]
    assert crawl["strategy"]["fail-fast"] is False
    assert crawl["strategy"]["matrix"] == {"leg": "${{ fromJSON(needs.setup.outputs.legs) }}"}
    run = next(s for s in crawl["steps"] if s.get("name") == "Run crawl tick")["run"]
    for flag in ("--only", "--store-gap-seconds", "--deadline-seconds"):
        assert flag in run
    assert "report" in jobs
    for name, job in jobs.items():
        needs = job.get("needs", [])
        assert "report" not in ([needs] if isinstance(needs, str) else needs), name
    for leg in list_crawlable_stores.crawl_legs(cli_module._enabled_retailers()):
        assert leg["deadline_seconds"] + 600 <= leg["timeout_minutes"] * 60
