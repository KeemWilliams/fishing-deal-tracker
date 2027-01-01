"""A stored product whose file cannot be written is left out with its deals;
the rest of the export is published."""

from __future__ import annotations

import json
import logging

import pytest

from fpt.export import runner
from fpt.export.storage import LocalStorage

from ._fresh_db import fresh_db, template_db  # noqa: F401
from .test_disabled_references import Market


def _claimed_deal(conn, slug: str) -> None:
    market = Market(conn, slug)
    offer, observation = market.sell(market.here, 4000)
    market.deal(offer, observation, kind="RETAILER_CLAIMED", reference=10000, lane="CLAIMED", claimed=10000)


@pytest.mark.parametrize("bad", ["a" * 201, "a" * 300, "frog/../../escape", "frog\\rod", ".hidden"])
def test_one_unwritable_slug_does_not_stop_the_export(fresh_db, tmp_path, caplog, bad):  # noqa: F811
    for slug in ("good", "b" * 200):
        _claimed_deal(fresh_db, slug)
    _claimed_deal(fresh_db, "bad")
    fresh_db.execute("UPDATE products SET slug = %s WHERE slug = 'bad'", (bad,))

    with caplog.at_level(logging.WARNING):
        outcome = runner.run_export(fresh_db, LocalStorage(tmp_path / "out"))

    assert outcome.promoted, outcome.gate_failures
    assert outcome.dropped["products"] == 1 and outcome.dropped["deals"] == 1
    feed = json.loads((tmp_path / "out" / "latest" / "deals.json").read_text())
    assert sorted(d["product_slug"] for d in feed["deals"]) == ["b" * 200, "good"]
    assert sorted(p.stem for p in (tmp_path / "out" / "latest" / "products").iterdir()) == ["b" * 200, "good"]
    assert "export.product_dropped" in caplog.text
