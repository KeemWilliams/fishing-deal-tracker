"""Captures -> private_deals, and nowhere the public export reads."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from fpt.capture.validate import validate_capture_payload
from fpt.export import queries, runner
from fpt.export.storage import LocalStorage
from fpt.private_lane.output import write_private_deals
from fpt.private_lane.pipeline import fetch_private_deals, process_pending_captures
from fpt.store.captures import insert_capture

NOW = datetime.now(timezone.utc)
MARK = "Zzprivate"


def _capture(cur, slug="one", *, price=4000, was=10000, hours_ago=0, **raw) -> int:
    payload = {
        "product_url": f"https://www.tacklewarehouse.com/{MARK}_{slug}.html",
        "title_raw": f"{MARK} Casting Rod {slug}",
        "current_price_cents": price,
        "was_price_cents": was,
        "captured_at": (NOW - timedelta(hours=hours_ago)).isoformat(),
        "raw": {
            "source": "listing_capture",
            "store_slug": "tackle_warehouse",
            "listing_url": "https://www.tacklewarehouse.com/catpage-CLEARROD.html",
            "image_url": f"https://img.tacklewarehouse.com/{MARK}.jpg",
            "was_price_label": "msrp",
            **raw,
        },
    }
    return insert_capture(cur, validate_capture_payload(payload))[0]


def _deals(db) -> list[dict]:
    return fetch_private_deals(db, now=NOW)


def _row(db, slug="one"):
    with db.cursor() as cur:
        cur.execute(
            "SELECT status, status_reason, discount_tier, category, price_cents FROM private_deals "
            "WHERE product_url LIKE %s",
            (f"%{MARK}\\_{slug}.html",),
        )
        return cur.fetchone()


def test_listing_capture_becomes_a_private_deal(db):
    with db.cursor() as cur:
        capture_id = _capture(cur)
    result = process_pending_captures(db)
    assert (result.processed, result.errors, result.outcomes["active"]) == (1, 0, 1)
    assert _row(db) == ("ACTIVE", None, "MAIN", "rod", 4000)
    [deal] = _deals(db)
    assert deal["is_claimed_discount"] and deal["claimed_reference_kind"] == "MSRP"
    with db.cursor() as cur:
        cur.execute("SELECT status FROM page_captures WHERE id = %s", (capture_id,))
        assert cur.fetchone()[0] == "LINKED"
    assert process_pending_captures(db).processed == 0


def test_second_tier(db):
    with db.cursor() as cur:
        _capture(cur, price=6000)
    process_pending_captures(db)
    assert _row(db)[2] == "SECOND"


def test_96_percent_off_is_rejected(db):
    with db.cursor() as cur:
        _capture(cur, price=800, was=20000)
    assert process_pending_captures(db).outcomes["rejected:implausible_discount"] == 1
    assert _row(db)[:2] == ("REJECTED", "implausible_discount")
    assert _deals(db) == []


def test_deep_discount_is_held_then_shown(db):
    with db.cursor() as cur:
        _capture(cur, price=1000, hours_ago=7)
    process_pending_captures(db)
    assert _row(db)[0] == "HELD" and _deals(db) == []
    with db.cursor() as cur:
        _capture(cur, price=1000)
    process_pending_captures(db)
    assert _row(db)[0] == "ACTIVE" and len(_deals(db)) == 1
    with db.cursor() as cur:
        _capture(cur, price=999)  # already shown: does not wait again
    process_pending_captures(db)
    assert _row(db)[0] == "ACTIVE"


def test_price_recovery_closes_the_deal_and_old_captures_do_not_reopen_it(db):
    with db.cursor() as cur:
        _capture(cur, hours_ago=2)
    process_pending_captures(db)
    with db.cursor() as cur:
        _capture(cur, price=9000)
    process_pending_captures(db)
    assert _row(db)[:2] == ("EXPIRED", "below_deal_threshold")
    with db.cursor() as cur:
        _capture(cur, price=3000, hours_ago=5)
    assert process_pending_captures(db).outcomes["ignored:older_than_stored"] == 1
    assert _row(db)[0] == "EXPIRED"


def test_stale_private_deal_is_left_out(db):
    with db.cursor() as cur:
        _capture(cur, hours_ago=40)
    process_pending_captures(db)
    assert _deals(db) == []


def test_routing(db):
    plain = {"title_raw": "Shimano Spinning Reel", "current_price_cents": 4000, "was_price_cents": 10000}
    with db.cursor() as cur:
        for url in ("https://www.scheels.com/p/reel", "https://www.example-tackle.com/p/reel"):
            insert_capture(cur, validate_capture_payload({**plain, "product_url": url}))
    result = process_pending_captures(db)
    assert result.outcomes == {"active": 1}
    with db.cursor() as cur:
        cur.execute("SELECT host FROM page_captures WHERE status = 'PENDING_REVIEW'")
        assert cur.fetchall() == [("www.example-tackle.com",)]


def test_forged_store_is_ignored(db):
    with db.cursor() as cur:
        _capture(cur, store_slug="academy")
    assert process_pending_captures(db).outcomes == {"ignored:store_host_mismatch": 1}
    assert _row(db) is None


def test_mismatched_image_and_listing_hosts_are_not_stored(db):
    with db.cursor() as cur:
        _capture(cur, image_url="https://evil.example/x.jpg", listing_url="http://www.tacklewarehouse.com/")
    process_pending_captures(db)
    [deal] = _deals(db)
    assert deal["image_url"] is None and deal["listing_url"] is None


def _public_counts(db) -> list[int]:
    with db.cursor() as cur:
        counts = []
        for table in ("deals", "listings", "offers", "price_observations", "products"):
            cur.execute(f"SELECT count(*) FROM {table}")  # noqa: S608 - fixed names
            counts.append(cur.fetchone()[0])
    return counts


def test_private_deal_never_reaches_the_public_feed(db, tmp_path):
    before = _public_counts(db), queries.fetch_fresh_active_deal_count(db, now=NOW)
    with db.cursor() as cur:
        _capture(cur)
        _capture(cur, "two", price=6000)
    process_pending_captures(db)
    assert len(_deals(db)) == 2

    assert (_public_counts(db), queries.fetch_fresh_active_deal_count(db, now=NOW)) == before
    for second_tier in (False, True):
        rows = queries.fetch_active_deal_rows(db, now=NOW, second_tier=second_tier)
        assert MARK.lower() not in json.dumps(rows, default=str).lower()

    outcome = runner.run_export(db, LocalStorage(tmp_path / "public"), now=NOW)
    assert outcome.promoted
    published = [p for p in (tmp_path / "public").rglob("*") if p.is_file()]
    assert published
    for path in published:
        assert MARK.lower() not in (path.name + path.read_text(encoding="utf-8")).lower(), path

    out = write_private_deals(_deals(db), generated_at=NOW, directory=tmp_path / "private")
    document = json.loads(out.read_text(encoding="utf-8"))
    assert document["private"] is True and len(document["deals"]) == 2
