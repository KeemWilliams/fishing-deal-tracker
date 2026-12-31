"""The age limits for deals, read from config/deal_rules.yaml and nowhere else."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

_DEAL_RULES_CONFIG = Path(__file__).resolve().parents[2] / "config" / "deal_rules.yaml"


@dataclass(frozen=True)
class ExpiryConfig:
    stale_hours: int          # ACTIVE deal not observed for this long: EXPIRED
    confirm_stale_hours: int  # unconfirmed deal older than this: REJECTED


def load_expiry_config(path: Path | None = None) -> ExpiryConfig:
    """Raises rather than guessing: a silent default could publish dead deals."""
    config_path = path or _DEAL_RULES_CONFIG
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            expiry = yaml.safe_load(fh)["deal_rules"]["expiry"]
        return ExpiryConfig(
            stale_hours=int(expiry["stale_hours"]),
            confirm_stale_hours=int(expiry["confirm_stale_hours"]),
        )
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
        raise RuntimeError(
            f"{config_path} must set integer deal_rules.expiry.stale_hours and confirm_stale_hours"
        ) from exc
