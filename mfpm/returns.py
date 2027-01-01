"""Money-weighted return, and what the same money would have done in a plain index fund."""

from __future__ import annotations

from datetime import date

from .ledger import units_for


def xirr(flows: list[tuple[date, float]], value: float, on: date) -> float | None:
    """Yearly return that explains the money put in and the value today. None if under 90 days of history."""
    if not flows or (on - min(d for d, _ in flows)).days < 90:
        return None
    cash = flows + [(on, value)]
    npv = lambda r: sum(a / (1 + r) ** ((d - on).days / 365) for d, a in cash)
    lo, hi = -0.99, 10.0
    if npv(lo) * npv(hi) > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if npv(lo) * npv(mid) > 0 else (lo, mid)
    return (lo + hi) / 2


def same_money_in(flows: list[tuple[date, float]], history: list[tuple[date, float]]) -> float:
    """Value today had every rupee gone in and out of the benchmark fund on the same dates."""
    units = 0.0
    for d, a in flows:
        units += units_for(-a, d, history)[1] if a < 0 else -a / units_for(a, d, history)[0]
    return units * history[-1][1]
