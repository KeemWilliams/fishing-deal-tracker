#!/usr/bin/env python3
"""Print the enabled store slugs as a compact JSON array, for the crawl matrix.

    echo "stores=$(python deploy/list_crawlable_stores.py)" >> "$GITHUB_OUTPUT"

Assign the output to a variable first if the step must fail when this script
does: `echo` hides the exit code of a command substitution.

The set of stores comes from `fpt.cli._enabled_retailers()`, the same call the
tick makes, so the matrix cannot drift from what the tick would crawl. Order is
config order. Exits 1, with nothing on stdout, if the config cannot be read or
no store is enabled.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Running this file by path puts deploy/ on sys.path, not the app root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _fail(code: str, message: str) -> int:
    print(json.dumps({"error": {"code": code, "message": message, "details": {}}}),
          file=sys.stderr)
    return 1


def main() -> int:
    try:
        # Imported here because some adapters read retailers.yaml at import
        # time, so a broken file can raise during the import itself.
        from fpt.cli import _enabled_retailers

        slugs = [retailer["slug"] for retailer in _enabled_retailers()]
    except ImportError:
        raise  # a missing dependency is not a config problem
    except Exception as exc:  # any unreadable or malformed config fails the step
        return _fail("CONFIG_UNREADABLE", f"retailers.yaml: {type(exc).__name__}: {exc}")

    if not slugs:
        return _fail("NO_ENABLED_STORES", "retailers.yaml has no enabled store")

    print(json.dumps(slugs, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
