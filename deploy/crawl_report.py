#!/usr/bin/env python3
"""Summarise one crawl run from the tick summaries its legs uploaded.

    python deploy/crawl_report.py <directory of result files>
    python deploy/crawl_report.py extract <tick.json> <results.json>

`extract` keeps only the per-store results of a tick summary, which is all a
leg uploads: artifacts of a public repository are public.

Prints, as Markdown, which stores were OK, empty, refused, failed, skipped or
never reported. Exits 1 when a quarter or more were not read (refused, failed
or no result). Nothing depends on the job that runs this, so a red result never
holds back publishing what the other stores gave.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Running this file by path puts deploy/ on sys.path, not the app root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

RED_SHARE = 0.25
_LABELS = (("ok", "OK"), ("empty", "Empty"), ("refused", "Refused"), ("failed", "Failed"),
           ("skipped", "Skipped (no time)"), ("missing", "No result"))
_NOT_READ = ("refused", "failed", "missing")


def build_report(directory: Path, expected: list[str]) -> tuple[bool, str]:
    """(red, markdown) for the tick summaries under `directory`."""
    results: dict[str, list[str]] = {name: [] for name, _ in _LABELS}
    for path in sorted(directory.rglob("*.json")):
        try:
            tick = json.loads(path.read_text(encoding="utf-8"))["results"]
            for name in results:
                results[name].extend(tick.get(name, []))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # cut off by a timeout or a crash: its stores show as "No result"
    seen = {slug for slugs in results.values() for slug in slugs}
    results["missing"] = [slug for slug in expected if slug not in seen]

    not_read = sum(len(results[name]) for name in _NOT_READ)
    red = bool(expected) and not_read >= len(expected) * RED_SHARE
    lines = ["## Crawl results", ""]
    lines += [
        f"- {label} ({len(results[name])}): {', '.join(results[name]) or 'none'}"
        for name, label in _LABELS
    ]
    lines += ["", f"{not_read} of {len(expected)} stores were not read."
              + (" This run is red." if red else "")]
    return red, "\n".join(lines) + "\n"


def extract_results(tick: Path, out: Path) -> None:
    """Writes nothing for a missing or cut-off summary: its stores then show
    as "No result"."""
    try:
        results = json.loads(tick.read_text(encoding="utf-8"))["results"]
        kept = {name: [str(slug) for slug in results[name]] for name, _ in _LABELS if name in results}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        print(f"{tick.name}: no store results to keep")
        return
    out.write_text(json.dumps({"results": kept}) + "\n", encoding="utf-8", newline="\n")


def main(argv: list[str]) -> int:
    if argv[:1] == ["extract"]:
        extract_results(Path(argv[1]), Path(argv[2]))
        return 0
    from fpt.cli import _enabled_retailers

    red, text = build_report(Path(argv[0]), [r["slug"] for r in _enabled_retailers()])
    print(text)
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
