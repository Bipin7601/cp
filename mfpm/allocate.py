"""Split the month's money, and spot a portfolio that new money alone cannot fix."""

from __future__ import annotations

from .errors import DataError


def split(held: dict[str, float], targets: dict[str, float], amount: int, minimum: int, step: int) -> dict[str, int]:
    """Send new money to whatever is furthest below target, in proportion to the gap.

    The result always adds up to `amount`, and no single purchase is below `minimum`.
    """
    if amount < minimum:
        raise DataError(f"₹{amount:,} is below the minimum purchase of ₹{minimum:,}.")
    total = sum(held.get(k, 0) for k in targets) + amount
    gap = {k: max(0.0, total * t / 100 - held.get(k, 0)) for k, t in targets.items()}
    live = {k: g for k, g in gap.items() if g > 0}
    while True:
        scale = amount / sum(live.values())
        out = {k: int(g * scale // step * step) for k, g in live.items()}
        small = [k for k, v in out.items() if v < minimum]
        if not small or len(live) == 1:
            break
        del live[min(small, key=lambda k: live[k])]  # drop the least needed and share its money out
    first = max(out, key=lambda k: live[k])
    out[first] += amount - sum(out.values())         # rounding left-over goes to the biggest gap
    return out


def drift(values: dict[str, float], cfg: dict) -> list[dict]:
    """Asset classes further from target than the allowed band."""
    total = sum(values.values())
    if total <= 0:
        return []
    actual, target = {}, {}
    for k, s in cfg["sleeves"].items():
        actual[s["asset"]] = actual.get(s["asset"], 0) + values.get(k, 0) / total * 100
        target[s["asset"]] = target.get(s["asset"], 0) + s["target_pct"]
    return [dict(asset=a, actual_pct=actual[a], target_pct=target[a])
            for a in target if abs(actual[a] - target[a]) > cfg["drift_band_pct"]]
