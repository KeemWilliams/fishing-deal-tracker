#!/usr/bin/env python3
"""Print the crawl matrix as a compact JSON array of legs, one line.

    echo "legs=$(python deploy/list_crawlable_stores.py)" >> "$GITHUB_OUTPUT"

Every Shopify store goes in one leg, which crawls them one at a time: Shopify
refuses (429) requests that many runners make at once, and per-process pacing
cannot see across runners. Each other store has its own leg, so none can starve
the rest. Which stores are Shopify comes from their adapter.

Assign the output to a variable first if the step must fail when this script
does: `echo` hides the exit code of a command substitution.

The set of stores comes from `fpt.cli._enabled_retailers()`, the same call the
tick makes, so the matrix cannot drift from what the tick would crawl. Order is
config order, with the Shopify leg first. Exits 1, with nothing on stdout, if the config cannot be read or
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


# A leg's --deadline-seconds, inside its job timeout, and the wait between
# stores. The Shopify leg runs about 16 stores at roughly 1 to 3 minutes each.
_SINGLE = {"deadline_seconds": 1500, "timeout_minutes": 40, "gap_seconds": 0}
_GROUP = {"deadline_seconds": 2700, "timeout_minutes": 60, "gap_seconds": 30}


def _is_shopify(retailer: dict) -> bool:
    from fpt.adapters._shopify_collection import ShopifyCollectionAdapter
    from fpt.adapters.registry import UnknownAdapterError, get_adapter

    try:
        adapter = get_adapter(retailer.get("adapter_slug", retailer["slug"]))
    except UnknownAdapterError:
        return False  # its own leg, where the tick reports it
    return isinstance(adapter, ShopifyCollectionAdapter)


def crawl_legs(retailers: list[dict]) -> list[dict]:
    shopify = [r["slug"] for r in retailers if _is_shopify(r)]
    legs = [{"name": "shopify", "stores": ",".join(shopify), **_GROUP}] if shopify else []
    legs += [
        {"name": r["slug"], "stores": r["slug"], **_SINGLE}
        for r in retailers if r["slug"] not in shopify
    ]
    return legs


def main() -> int:
    try:
        # Imported here because some adapters read retailers.yaml at import
        # time, so a broken file can raise during the import itself.
        from fpt.cli import _enabled_retailers

        legs = crawl_legs(_enabled_retailers())
    except ImportError:
        raise  # a missing dependency is not a config problem
    except Exception as exc:  # any unreadable or malformed config fails the step
        return _fail("CONFIG_UNREADABLE", f"retailers.yaml: {type(exc).__name__}: {exc}")

    if not legs:
        return _fail("NO_ENABLED_STORES", "retailers.yaml has no enabled store")

    print(json.dumps(legs, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
