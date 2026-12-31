"""Writes the owner's private artifact. Deliberately not an `fpt.export` storage
backend: nothing that publishes the public feed reads or writes this directory,
and it is gitignored.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from fpt.private_lane.stores import STORES

PRIVATE_DIR = Path(__file__).resolve().parents[2] / "private"
FILE_NAME = "private-deals.json"


def _json_value(value):
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")


def write_private_deals(deals: list[dict], *, generated_at: datetime, directory: Path = PRIVATE_DIR) -> Path:
    names = {s.slug: s.name for s in STORES}
    document = {
        "private": True,
        "notice": "Personal use only. Do not publish. Discounts are the store's own claim.",
        "generated_at": generated_at,
        "deals": [{**deal, "store_name": names.get(deal["store_slug"])} for deal in deals],
    }
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / FILE_NAME
    partial = path.with_suffix(".tmp")
    partial.write_text(json.dumps(document, indent=2, default=_json_value) + "\n", encoding="utf-8")
    os.replace(partial, path)
    return path
