"""Passing many rows to one statement, read back with `jsonb_to_recordset`."""

from __future__ import annotations

import json
from datetime import date


def rows_param(rows: list[dict]) -> str:
    """Dates and datetimes go as ISO strings; None stays NULL."""
    def encode(value):
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError(f"cannot send {type(value).__name__} in a bulk row")

    return json.dumps(rows, default=encode)
