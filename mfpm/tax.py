"""Rough tax and exit-load cost of selling, so a switch is only suggested when it is worth it."""

from __future__ import annotations

from datetime import date


def _older_than(bought: date, on: date, months: int) -> bool:
    y, m = divmod(bought.year * 12 + bought.month - 1 + months, 12)
    return (on.year, on.month, on.day) > (y, m + 1, bought.day)


def on_sale(lots: list[dict], price: float, asset: str, on: date, cfg: dict) -> dict:
    """Estimate for selling every lot at `price`. Assumes the yearly equity exemption is unused."""
    t, slab = cfg["tax"], cfg["tax_slab_pct"]
    long = short = load = 0.0
    long_months = {"equity": t["equity_long_months"], "gold": t["gold_long_months"]}.get(asset)
    for x in lots:
        gain = x["units"] * price - x["cost"]
        if long_months and _older_than(x["date"], on, long_months):
            long += gain
        else:
            short += gain
        if not _older_than(x["date"], on, 12):
            load += x["units"] * price * t["exit_load_pct"] / 100
    if short < 0:                       # a short-term loss reduces long-term gains, not the reverse
        long, short = long + short, 0.0
    if asset == "equity":
        due = max(0.0, long - t["equity_ltcg_exempt"]) * t["equity_ltcg_pct"] + short * t["equity_stcg_pct"]
    elif asset == "gold":
        due = max(0.0, long) * t["gold_ltcg_pct"] + short * slab
    else:
        due = short * slab
    return dict(tax=due / 100 * (1 + t["cess_pct"] / 100), exit_load=load)
