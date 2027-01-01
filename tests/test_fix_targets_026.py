"""The classifier must never disagree with a category migration 026 set, and
new slugs stay short enough to be file names."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fpt.core.classify import classify
from fpt.store.categorize import category_of
from fpt.store.slug import MAX_SLUG, product_slug, slugify
from tests._targets_026 import TARGETS


def test_the_table_here_matches_the_migration():
    sql = (Path(__file__).resolve().parents[1] / "db" / "migrations"
           / "026_fix_names_brands_categories.up.sql").read_text("utf-8")
    found = re.findall(r"\('([a-z0-9-]+)',\s+'(\w+)', '(\w+)'\)", sql)
    assert sorted(found) == sorted((t.slug, t.wrong, t.right) for t in TARGETS)
    assert len(TARGETS) == 30


@pytest.mark.parametrize("target", TARGETS, ids=lambda t: t.title)
def test_the_real_title_never_points_elsewhere(target):
    for url in (target.url, None):
        assert category_of(target.title, {}, url) in (target.right, None)


def test_cold_snap_is_a_brand_not_a_snap():
    assert classify("Cold Snap Maki Plastic Craigi XL Ice Fishing Lure") is None
    assert classify("Eagle Claw Barrel Swivel with Safety Snap") == "terminal"
    assert classify("Owner Crosslock Snaps") == "terminal"


def test_a_counted_bait_box_kit_is_not_storage():
    assert classify("Haul Of Fame Bass Bait Box Kit - Assorted, 39 Piece") is None
    assert classify("Frabill Bait Box") == "tackle_storage"


def test_a_short_slug_is_unchanged():
    assert product_slug("Acme Spoon", "acme-spoon") == "acme-spoon-acme-spoon"


def test_a_long_slug_is_cut_at_a_word_and_stays_unique_and_stable():
    long = " ".join(["stainless"] * 30)
    one = product_slug(long + " one", "m")
    assert len(one) <= MAX_SLUG <= 120
    assert one == product_slug(long + " one", "m")
    assert one != product_slug(long + " two", "m")
    head, digest = one.rsplit("-", 1)
    assert re.fullmatch(r"[0-9a-f]{8}", digest)
    assert slugify(long).startswith(head + "-")


def test_one_endless_word_is_still_capped():
    assert len(product_slug("x" * 500, "y" * 500)) <= MAX_SLUG
