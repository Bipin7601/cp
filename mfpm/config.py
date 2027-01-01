"""Load config/plan.yaml and refuse to run on settings that do not make sense."""

from __future__ import annotations

from pathlib import Path

import yaml

from .errors import DataError

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config" / "plan.yaml"

VALID_ASSETS = ("equity", "gold", "debt")
VALID_RULES = ("tracking", "cheapest", "quality_active", "arbitrage")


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
        if s["asset"] not in VALID_ASSETS:
            raise DataError(f"{key}: asset must be equity, gold or debt.")
        if s["rule"] not in VALID_RULES:
            raise DataError(f"{key}: rule must be one of {', '.join(VALID_RULES)}.")
        tc = s.get("tax_class")
        if tc is not None and tc not in VALID_ASSETS:
            raise DataError(f"{key}: tax_class must be equity, gold or debt.")
        ck = s.get("cost_kind")
        if ck is not None and ck not in ("ter", "ber"):
            raise DataError(f"{key}: cost_kind must be ter or ber.")
    if cfg["monthly_amount"] < cfg["min_purchase"]:
        raise DataError("monthly_amount is below min_purchase.")
    max_amc = cfg.get("max_amc_pct")
    if max_amc is not None and not (0 < max_amc <= 100):
        raise DataError("max_amc_pct must be between 0 and 100.")
    srm = cfg.get("sell_rebalance_months")
    if srm is not None and srm < 1:
        raise DataError("sell_rebalance_months must be at least 1.")
    surcharge = cfg.get("tax", {}).get("surcharge_pct", 0)
    if surcharge < 0:
        raise DataError("tax.surcharge_pct cannot be negative.")
    strikes = cfg.get("review", {}).get("active_watchlist_strikes")
    if strikes is not None and strikes < 1:
        raise DataError("review.active_watchlist_strikes must be at least 1.")


def targets(cfg: dict) -> dict[str, float]:
    return {k: s["target_pct"] for k, s in cfg["sleeves"].items()}


def tax_class(sleeve: dict) -> str:
    """Tax classification of a sleeve (e.g. arbitrage is defensive in risk, equity in tax)."""
    return sleeve.get("tax_class", sleeve["asset"])
