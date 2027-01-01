"""Choose one fund per sleeve, enforce AMC limits, and review the ones already held.

Funds are dicts: name, benchmark, size_cr, nav, r (direct-plan return by years),
b (benchmark return by years), and optional ir (AMFI direct Information Ratio by years).
"""

from __future__ import annotations

from .errors import DataError

TRACK_YEARS = (3, 5)


def shortfall(f: dict, years=TRACK_YEARS) -> float | None:
    """Average return given up against the benchmark, in % a year. Lower is better."""
    gaps = [f["b"][y] - f["r"][y] for y in years if f["r"].get(y) is not None and f["b"].get(y) is not None]
    return sum(gaps) / len(gaps) if len(gaps) == len(years) else None


def shortfall_stability(f: dict) -> float:
    """Difference between 3Y and 5Y tracking shortfall; smaller means steadier tracking."""
    g3, g5 = shortfall(f, (3,)), shortfall(f, (5,))
    return abs(g3 - g5) if g3 is not None and g5 is not None else 0.0


def avg_net_return(f: dict) -> float | None:
    """Weighted 3Y/5Y net direct CAGR (used for Arbitrage where AMFI benchmark is often null)."""
    r3, r5 = f["r"].get(3), f["r"].get(5)
    if r3 is None or r5 is None:
        return None
    return 0.6 * r3 + 0.4 * r5


def eligible(funds: list[dict], sleeve: dict) -> list[dict]:
    """Funds that pass the sleeve's rules, best first for a tracking sleeve."""
    rule = sleeve["rule"]
    out = []
    for f in funds:
        size = f["size_cr"] or 0
        if size < sleeve["min_size_cr"] or size > sleeve.get("max_size_cr", float("inf")):
            continue
        if any(x.upper() in f["name"].upper() for x in sleeve.get("exclude", [])):
            continue
        if sleeve.get("benchmark") and f["benchmark"].upper().strip() != sleeve["benchmark"].upper():
            continue
        if rule == "tracking" and shortfall(f) is None:
            continue
        if rule == "arbitrage" and avg_net_return(f) is None:
            continue
        ahead = [shortfall(f, (y,)) for y in sleeve.get("must_beat_benchmark_years", [])]
        if any(g is None or g >= 0 for g in ahead):
            continue
        out.append(f)

    if rule == "tracking" and out:
        tie_band = float(sleeve.get("tie_band_pct", 0.0))
        if tie_band > 0:
            best_sf = min(shortfall(f) for f in out)
            near = [f for f in out if shortfall(f) <= best_sf + tie_band + 1e-9]
            rest = [f for f in out if shortfall(f) > best_sf + tie_band + 1e-9]
            near.sort(key=lambda f: (shortfall_stability(f), -(f["size_cr"] or 0), round(shortfall(f), 6), f["name"]))
            rest.sort(key=lambda f: (shortfall(f), -(f["size_cr"] or 0), f["name"]))
            return near + rest
        return sorted(out, key=shortfall)
    return out


def filter_by_amc(
    candidates: list[dict],
    sleeve: dict,
    used_amc_pct: dict[str, float],
    amc_of_fund,
    max_amc_pct: float,
) -> tuple[list[dict], bool]:
    """Keep candidates that do not push any AMC above max(max_amc_pct, sleeve target_pct)."""
    if not candidates:
        return [], False
    cap = max(float(max_amc_pct), float(sleeve["target_pct"]))
    allowed = [
        f for f in candidates
        if used_amc_pct.get(amc_of_fund(f), 0.0) + float(sleeve["target_pct"]) <= cap + 1e-9
    ]
    if allowed:
        return allowed, False
    return candidates, True


def _minmax(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi - lo <= 1e-12:
        return [1.0] * len(values)
    return [(v - lo) / (hi - lo) for v in values]


def _choose_quality_active(candidates: list[dict], sleeve: dict, costs: dict[str, float], metrics: dict[str, dict]) -> dict:
    max_size = float(sleeve.get("max_size_cr", 25000))
    beats, downs, irs, effs = [], [], [], []
    raw_meta: list[dict] = []

    for f in candidates:
        name = f["name"]
        m = metrics.get(name) or {}
        alphas = [f["r"][y] - f["b"][y] for y in (3, 5) if f["r"].get(y) is not None and f["b"].get(y) is not None]
        avg_alpha = sum(alphas) / len(alphas) if alphas else 0.0

        beat = m["beat_pct"] if m.get("beat_pct") is not None else 50.0 + 5.0 * avg_alpha
        dcr = m["dcr_pct"] if m.get("dcr_pct") is not None else 95.0
        ir_vals = [v for y in (3, 5) if (v := (f.get("ir") or {}).get(y)) is not None]
        ir_avg = sum(ir_vals) / len(ir_vals) if ir_vals else avg_alpha / 4.0
        ter = costs[name]
        eff = -ter - 0.15 * ((f["size_cr"] or 0) / max_size)

        beats.append(beat)
        downs.append(100.0 - dcr)
        irs.append(ir_avg)
        effs.append(eff)
        raw_meta.append(dict(beat_pct=m.get("beat_pct"), dcr_pct=m.get("dcr_pct"), ir_avg=round(ir_avg, 2), ter=ter))

    nb, nd, ni, ne = _minmax(beats), _minmax(downs), _minmax(irs), _minmax(effs)
    scored = []
    for i, f in enumerate(candidates):
        score = 0.35 * nb[i] + 0.25 * nd[i] + 0.25 * ni[i] + 0.15 * ne[i]
        scored.append((score, -costs[f["name"]], f["name"], f, raw_meta[i]))

    best_score, _, _, winner, meta = max(scored, key=lambda x: (x[0], x[1], x[2]))
    parts = [f"IR {meta['ir_avg']:.2f}", f"TER {meta['ter']:.2f}%", f"AUM ₹{winner['size_cr']:,.0f} Cr"]
    if meta["beat_pct"] is not None:
        parts.insert(0, f"3Y roll beat {meta['beat_pct']:.0f}%")
    if meta["dcr_pct"] is not None:
        parts.insert(1, f"DCR {meta['dcr_pct']:.0f}%")
    return dict(winner, _why=", ".join(parts), _score=round(best_score, 3), _metrics=meta)


def _choose_arbitrage(candidates: list[dict], sleeve: dict, costs: dict[str, float], metrics: dict[str, dict]) -> dict:
    max_ter = float(sleeve.get("max_ter_pct", 1.0))
    label = "BER" if sleeve.get("cost_kind") == "ber" else "TER"
    affordable = [f for f in candidates if costs[f["name"]] <= max_ter + 1e-9]
    if not affordable:
        raise DataError(
            f"No eligible fund for {sleeve.get('label', 'arbitrage')} has {label} <= {max_ter:.2f}%."
        )
    clean = [
        f for f in affordable
        if (metrics.get(f["name"]) or {}).get("neg_90d_share") is None
        or (metrics.get(f["name"]) or {})["neg_90d_share"] <= 0.05
    ]
    pool = clean or affordable
    winner = max(pool, key=lambda f: (avg_net_return(f), -costs[f["name"]], f["size_cr"] or 0, f["name"]))
    net = avg_net_return(winner)
    return dict(
        winner,
        _why=f"3Y/5Y net {net:.2f}%/yr, {label} {costs[winner['name']]:.2f}%, AUM ₹{winner['size_cr']:,.0f} Cr",
    )


def choose(candidates: list[dict], sleeve: dict, costs_of, metrics_of=None) -> dict:
    """`costs_of` takes fund names and returns {name: cost in %}; `metrics_of` optionally returns quant metrics."""
    if not candidates:
        raise DataError(f"No fund passes the rules for {sleeve.get('label', 'this sleeve')}. Check config/plan.yaml.")
    rule = sleeve["rule"]
    if rule == "tracking":
        winner = candidates[0]
        return dict(winner, _why=f"shortfall {shortfall(winner):.2f}%/yr, AUM ₹{winner['size_cr']:,.0f} Cr")

    costs = costs_of([f["name"] for f in candidates])
    missing = [n for n, c in costs.items() if c is None]
    if missing:
        raise DataError(f"No cost found for: {', '.join(missing)}. Not guessing which fund is best.")

    if rule == "cheapest":
        winner = min(candidates, key=lambda f: (costs[f["name"]], f["name"]))
        return dict(winner, _why=f"lowest cost of {len(candidates)} eligible, TER {costs[winner['name']]:.2f}%, AUM ₹{winner['size_cr']:,.0f} Cr")

    metrics = metrics_of(candidates) if metrics_of else {}
    if rule == "quality_active":
        return _choose_quality_active(candidates, sleeve, costs, metrics)
    if rule == "arbitrage":
        return _choose_arbitrage(candidates, sleeve, costs, metrics)
    raise DataError(f"Unsupported selection rule: {rule}")


def review_fund_detailed(
    held: dict,
    best: dict,
    sleeve: dict,
    rules: dict,
    held_metrics: dict | None = None,
    held_cost: float | None = None,
) -> tuple[str | None, str | None]:
    """Return (reason, kind) where kind is 'structural' (act immediately) or 'performance' (watchlist-gated)."""
    size = held["size_cr"] or 0
    if size < sleeve["min_size_cr"] / 2:
        return f"has shrunk to ₹{size:,.0f} crore", "structural"

    rule = sleeve["rule"]
    if rule == "tracking":
        mine, top = shortfall(held), shortfall(best)
        if mine is not None and top is not None and mine - top > rules["tracking_lag_pct"]:
            return f"is {mine - top:.2f}% a year behind {best['name']}, which follows the same benchmark", "structural"
        return None, None

    if rule == "arbitrage":
        max_fee = sleeve.get("max_ter_pct")
        label = "base fee (BER)" if sleeve.get("cost_kind") == "ber" else "expense ratio"
        if held_cost is not None and max_fee is not None and held_cost > float(max_fee) + 1e-9:
            return f"raised its {label} to {held_cost:.2f}% (above the {float(max_fee):.2f}% limit)", "structural"
        mine, top = avg_net_return(held), avg_net_return(best)
        lag_cap = rules.get("arbitrage_lag_pct", 0.35)
        if mine is not None and top is not None and top - mine > lag_cap:
            return f"is {top - mine:.2f}% a year behind {best['name']} on net 3Y/5Y return", "structural"
        return None, None

    if sleeve.get("max_size_cr") and size > sleeve["max_size_cr"] * 1.5:
        return f"has grown to ₹{size:,.0f} crore (above 1.5x the liquidity cap); redirect new money", "structural"

    years = rules["active_trail_years"]
    gaps = [shortfall(held, (y,)) for y in years]
    if all(g is not None and g > 0 for g in gaps):
        if held_metrics:
            beat = held_metrics.get("beat_pct")
            if beat is not None and beat >= rules.get("min_rolling_beat_pct", 50.0):
                return None, None
        detail = " and ".join(f"{g:.1f}% a year over {y} years" for g, y in zip(gaps, years))
        return f"is behind its own benchmark by {detail}", "performance"
    return None, None


def review_fund(
    held: dict,
    best: dict,
    sleeve: dict,
    rules: dict,
    held_metrics: dict | None = None,
    held_cost: float | None = None,
) -> str | None:
    """A plain-language reason to replace a held fund, or None to keep it."""
    return review_fund_detailed(held, best, sleeve, rules, held_metrics=held_metrics, held_cost=held_cost)[0]
