"""Choose one fund per sleeve, and review the ones already held.

Funds are dicts: name, benchmark, size_cr, nav, r (direct-plan return by years), b (benchmark return by years).
"""

from __future__ import annotations

from .errors import DataError

TRACK_YEARS = (3, 5)


def shortfall(f: dict, years=TRACK_YEARS) -> float | None:
    """Average return given up against the benchmark, in % a year. Lower is better."""
    gaps = [f["b"][y] - f["r"][y] for y in years if f["r"].get(y) is not None and f["b"].get(y) is not None]
    return sum(gaps) / len(gaps) if len(gaps) == len(years) else None


def eligible(funds: list[dict], sleeve: dict) -> list[dict]:
    """Funds that pass the sleeve's rules, best first for a tracking sleeve."""
    out = []
    for f in funds:
        size = f["size_cr"] or 0
        if size < sleeve["min_size_cr"] or size > sleeve.get("max_size_cr", float("inf")):
            continue
        if any(x.upper() in f["name"].upper() for x in sleeve.get("exclude", [])):
            continue
        if sleeve.get("benchmark") and f["benchmark"].upper().strip() != sleeve["benchmark"].upper():
            continue
        if sleeve["rule"] == "tracking" and shortfall(f) is None:
            continue
        ahead = [shortfall(f, (y,)) for y in sleeve.get("must_beat_benchmark_years", [])]
        if any(g is None or g >= 0 for g in ahead):
            continue
        out.append(f)
    return sorted(out, key=shortfall) if sleeve["rule"] == "tracking" else out


def choose(candidates: list[dict], sleeve: dict, costs_of) -> dict:
    """`costs_of` takes fund names and returns {name: cost in %}; only called when cost decides."""
    if not candidates:
        raise DataError(f"No fund passes the rules for {sleeve.get('label', 'this sleeve')}. Check config/plan.yaml.")
    if sleeve["rule"] == "tracking":
        return candidates[0]
    costs = costs_of([f["name"] for f in candidates])
    missing = [n for n, c in costs.items() if c is None]
    if missing:
        raise DataError(f"No cost found for: {', '.join(missing)}. Not guessing which fund is cheapest.")
    return min(candidates, key=lambda f: (costs[f["name"]], f["name"]))


def review_fund(held: dict, best: dict, sleeve: dict, rules: dict) -> str | None:
    """A plain-language reason to replace a held fund, or None to keep it."""
    if (held["size_cr"] or 0) < sleeve["min_size_cr"] / 2:
        return f"has shrunk to ₹{held['size_cr'] or 0:,.0f} crore"
    if sleeve["rule"] == "tracking":
        mine, top = shortfall(held), shortfall(best)
        if mine is not None and mine - top > rules["tracking_lag_pct"]:
            return f"is {mine - top:.2f}% a year behind {best['name']}, which follows the same benchmark"
        return None
    years = rules["active_trail_years"]
    gaps = [shortfall(held, (y,)) for y in years]
    if all(g is not None and g > 0 for g in gaps):
        detail = " and ".join(f"{g:.1f}% a year over {y} years" for g, y in zip(gaps, years))
        return f"is behind its own benchmark by {detail}"
    return None
