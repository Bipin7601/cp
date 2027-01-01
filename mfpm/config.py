"""Load config/plan.yaml and refuse to run on settings that do not make sense."""

from __future__ import annotations

from pathlib import Path

import yaml

from .errors import DataError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config" / "plan.yaml"


def load(path: str | Path = DEFAULT_PATH) -> dict:
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    validate(cfg)
    return cfg


def validate(cfg: dict) -> None:
    total = sum(s["target_pct"] for s in cfg["sleeves"].values())
    if abs(total - 100) > 1e-9:
        raise DataError(f"Targets in config/plan.yaml add up to {total:g}%, not 100%.")
    for key, s in cfg["sleeves"].items():
        if s["asset"] not in ("equity", "gold", "debt"):
            raise DataError(f"{key}: asset must be equity, gold or debt.")
        if s["rule"] not in ("tracking", "cheapest"):
            raise DataError(f"{key}: rule must be tracking or cheapest.")
    if cfg["monthly_amount"] < cfg["min_purchase"]:
        raise DataError("monthly_amount is below min_purchase.")


def targets(cfg: dict) -> dict[str, float]:
    return {k: s["target_pct"] for k, s in cfg["sleeves"].items()}
