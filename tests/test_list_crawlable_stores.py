"""deploy/list_crawlable_stores.py builds the crawl matrix. Reads YAML only:
no database, no network."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import fpt.cli as cli_module
from deploy import list_crawlable_stores

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "list_crawlable_stores.py"
CONFIG = ROOT / "config" / "retailers.yaml"


def _emit(capsys) -> tuple[int, str, str]:
    code = list_crawlable_stores.main()
    out, err = capsys.readouterr()
    return code, out, err


def _use_config(monkeypatch, tmp_path: Path, text: str) -> None:
    (tmp_path / "retailers.yaml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(cli_module, "CONFIG_DIR", tmp_path)


def test_lists_every_enabled_store_in_the_real_config(capsys):
    # Counted from the raw text, independently of the YAML parser under test.
    enabled_lines = re.findall(r"(?m)^ {4}enabled: true\b", CONFIG.read_text(encoding="utf-8"))

    code, out, _ = _emit(capsys)
    slugs = [slug for leg in json.loads(out) for slug in leg["stores"].split(",")]

    assert code == 0
    assert len(slugs) == len(enabled_lines) > 0
    assert len(set(slugs)) == len(slugs)
    assert {"sportsmans_warehouse", "rodlocker"} <= set(slugs)
    assert not {"dicks", "academy", "basspro", "scheels"} & set(slugs)


def test_script_prints_one_compact_json_line_in_a_stable_order(tmp_path):
    # Run by path from another directory, as a workflow step would not have
    # the app root on sys.path.
    runs = [
        subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path,
                       capture_output=True, text=True, check=True).stdout
        for _ in range(2)
    ]

    assert runs[0] == runs[1]
    assert runs[0] == json.dumps(json.loads(runs[0]), separators=(",", ":")) + "\n"


def test_keeps_config_order_and_only_truthy_enabled(monkeypatch, tmp_path, capsys):
    _use_config(monkeypatch, tmp_path, """
retailers:
  - {slug: zulu, enabled: true}
  - {slug: off, enabled: false}
  - {slug: unset}
  - {slug: alpha, enabled: true}
""")

    code, out, _ = _emit(capsys)

    assert code == 0
    assert [leg["stores"] for leg in json.loads(out)] == ["zulu", "alpha"]


@pytest.mark.parametrize(
    ("text", "error_code"),
    [
        ("retailers: [", "CONFIG_UNREADABLE"),
        ("retailers:\n  - {enabled: true}\n", "CONFIG_UNREADABLE"),
        ("", "NO_ENABLED_STORES"),
        ("retailers:\n  - {slug: off, enabled: false}\n", "NO_ENABLED_STORES"),
    ],
)
def test_bad_or_empty_config_fails_with_nothing_on_stdout(
    monkeypatch, tmp_path, capsys, text, error_code
):
    _use_config(monkeypatch, tmp_path, text)

    code, out, err = _emit(capsys)

    assert code == 1
    assert out == ""
    assert json.loads(err)["error"]["code"] == error_code
