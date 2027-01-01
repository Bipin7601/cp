"""Deterministic daily-NAV analytics: rolling beat rate, downside risk, style R² and holdings overlap."""

from __future__ import annotations

import math
from bisect import bisect_right
from datetime import date, timedelta
from statistics import median


def month_ends(history: list[tuple[date, float]]) -> list[tuple[tuple[int, int], float]]:
    """Last available NAV for each calendar (year, month), oldest first."""
    by_month: dict[tuple[int, int], tuple[date, float]] = {}
    for d, nav in history:
        if nav <= 0:
            continue
        ym = (d.year, d.month)
        prev = by_month.get(ym)
        if prev is None or d >= prev[0]:
            by_month[ym] = (d, nav)
    return [(ym, by_month[ym][1]) for ym in sorted(by_month)]


def monthly_returns(history: list[tuple[date, float]], lookback_months: int = 60) -> dict[tuple[int, int], float]:
    """Month-end percentage returns, sliced to the latest `lookback_months`."""
    ends = month_ends(history)
    out: dict[tuple[int, int], float] = {}
    for i in range(1, len(ends)):
        (y0, m0), p0 = ends[i - 1]
        (y1, m1), p1 = ends[i]
        gap = (y1 - y0) * 12 + (m1 - m0)
        if 1 <= gap <= 2 and p0 > 0:
            out[(y1, m1)] = (p1 / p0 - 1.0) * 100.0
    keys = sorted(out)[-lookback_months:]
    return {k: out[k] for k in keys}


def _nav_on_or_before(
    dates: list[date], navs: list[float], target: date, max_gap_days: int = 10
) -> tuple[date, float] | None:
    idx = bisect_right(dates, target) - 1
    if idx < 0 or (target - dates[idx]).days > max_gap_days:
        return None
    return dates[idx], navs[idx]


def rolling_beat_rate(
    fund_hist: list[tuple[date, float]],
    bench_hist: list[tuple[date, float]],
    window_days: int = 1095,
    lookback_days: int = 1826,
    min_windows: int = 60,
) -> dict | None:
    """Share of rolling windows (default 3Y) where the fund beat its benchmark proxy."""
    if not fund_hist or not bench_hist:
        return None
    f_sorted = sorted((d, n) for d, n in fund_hist if n > 0)
    b_sorted = sorted((d, n) for d, n in bench_hist if n > 0)
    if not f_sorted or not b_sorted:
        return None
    f_dates, f_navs = [d for d, _ in f_sorted], [n for _, n in f_sorted]
    b_dates, b_navs = [d for d, _ in b_sorted], [n for _, n in b_sorted]

    end = min(f_dates[-1], b_dates[-1])
    start_eval = end - timedelta(days=lookback_days)

    alphas: list[float] = []
    for d, b_now in zip(b_dates, b_navs):
        if d < start_eval or d > end:
            continue
        f_now_pair = _nav_on_or_before(f_dates, f_navs, d)
        if f_now_pair is None:
            continue
        anchor = d - timedelta(days=window_days)
        f_old_pair = _nav_on_or_before(f_dates, f_navs, anchor)
        b_old_pair = _nav_on_or_before(b_dates, b_navs, anchor)
        if f_old_pair is None or b_old_pair is None:
            continue
        f_span = (f_now_pair[0] - f_old_pair[0]).days
        b_span = (d - b_old_pair[0]).days
        if f_span < window_days - 15 or b_span < window_days - 15:
            continue
        f_cagr = ((f_now_pair[1] / f_old_pair[1]) ** (365.25 / f_span) - 1.0) * 100.0
        b_cagr = ((b_now / b_old_pair[1]) ** (365.25 / b_span) - 1.0) * 100.0
        alphas.append(f_cagr - b_cagr)

    if len(alphas) < min_windows:
        return None
    beat_pct = sum(1 for a in alphas if a > 0) / len(alphas) * 100.0
    return {
        "beat_pct": round(beat_pct, 2),
        "median_alpha_pct": round(median(alphas), 2),
        "windows": len(alphas),
    }


def max_drawdown_pct(history: list[tuple[date, float]], lookback_months: int = 60) -> float | None:
    """Peak-to-trough month-end fall in % (positive number)."""
    ends = month_ends(history)[-lookback_months:]
    if len(ends) < 2:
        return None
    peak = ends[0][1]
    worst = 0.0
    for _, nav in ends:
        if nav > peak:
            peak = nav
        dd = (peak - nav) / peak * 100.0 if peak > 0 else 0.0
        if dd > worst:
            worst = dd
    return round(worst, 2)


def downside_risk(
    fund_hist: list[tuple[date, float]],
    bench_hist: list[tuple[date, float]],
    rf_annual_pct: float = 6.5,
    lookback_months: int = 60,
    min_months: int = 24,
) -> dict | None:
    """Downside Capture Ratio (%), annualized Sortino ratio, and month-end max drawdown."""
    f_m = monthly_returns(fund_hist, lookback_months)
    b_m = monthly_returns(bench_hist, lookback_months)
    common = sorted(set(f_m) & set(b_m))[-lookback_months:]
    if len(common) < min_months:
        return None

    f_rets = [f_m[k] for k in common]
    b_rets = [b_m[k] for k in common]

    down_pairs = [(fr, br) for fr, br in zip(f_rets, b_rets) if br < 0]
    if down_pairs:
        mean_f = sum(fr for fr, _ in down_pairs) / len(down_pairs)
        mean_b = sum(br for _, br in down_pairs) / len(down_pairs)
        dcr = max(-50.0, min(250.0, (mean_f / mean_b) * 100.0)) if mean_b < 0 else 100.0
    else:
        dcr = 100.0

    rf_m = ((1.0 + rf_annual_pct / 100.0) ** (1.0 / 12.0) - 1.0) * 100.0
    excess = [fr - rf_m for fr in f_rets]
    down_sq = [min(0.0, e) ** 2 for e in excess]
    down_dev_ann = math.sqrt(sum(down_sq) / len(down_sq)) * math.sqrt(12.0)
    mean_excess_ann = (sum(excess) / len(excess)) * 12.0
    sortino = round(mean_excess_ann / down_dev_ann, 3) if down_dev_ann > 1e-9 else None

    return {
        "dcr_pct": round(dcr, 2),
        "sortino": sortino,
        "max_dd_pct": max_drawdown_pct(fund_hist, lookback_months),
        "months": len(common),
    }


def negative_window_share(
    fund_hist: list[tuple[date, float]],
    window_days: int = 90,
    lookback_days: int = 1826,
    min_windows: int = 30,
) -> float | None:
    """Fraction (0..1) of rolling `window_days` periods with negative return."""
    if not fund_hist:
        return None
    pts = sorted((d, n) for d, n in fund_hist if n > 0)
    if not pts:
        return None
    dates, navs = [d for d, _ in pts], [n for _, n in pts]
    end = dates[-1]
    start_eval = end - timedelta(days=lookback_days)
    total = neg = 0
    for d, nav in zip(dates, navs):
        if d < start_eval:
            continue
        old = _nav_on_or_before(dates, navs, d - timedelta(days=window_days))
        if old is None:
            continue
        total += 1
        if nav < old[1]:
            neg += 1
    if total < min_windows:
        return None
    return round(neg / total, 4)


def style_r2(
    small_hist: list[tuple[date, float]],
    large_hist: list[tuple[date, float]],
    mid_hist: list[tuple[date, float]],
    lookback_months: int = 36,
    min_months: int = 18,
) -> float | None:
    """Multiple-regression R² of small-cap monthly returns explained by Nifty 50 + Midcap 150."""
    y_m = monthly_returns(small_hist, lookback_months)
    x1_m = monthly_returns(large_hist, lookback_months)
    x2_m = monthly_returns(mid_hist, lookback_months)
    common = sorted(set(y_m) & set(x1_m) & set(x2_m))[-lookback_months:]
    if len(common) < min_months:
        return None

    ys = [y_m[k] for k in common]
    x1s = [x1_m[k] for k in common]
    x2s = [x2_m[k] for k in common]
    n = len(common)
    my, m1, m2 = sum(ys) / n, sum(x1s) / n, sum(x2s) / n

    uy = [v - my for v in ys]
    u1 = [v - m1 for v in x1s]
    u2 = [v - m2 for v in x2s]

    s11 = sum(a * a for a in u1)
    s22 = sum(a * a for a in u2)
    s12 = sum(a * b for a, b in zip(u1, u2))
    s1y = sum(a * b for a, b in zip(u1, uy))
    s2y = sum(a * b for a, b in zip(u2, uy))
    syy = sum(a * a for a in uy)

    det = s11 * s22 - s12 * s12
    if syy <= 1e-12 or abs(det) <= 1e-12:
        return None
    b1 = (s22 * s1y - s12 * s2y) / det
    b2 = (-s12 * s1y + s11 * s2y) / det
    sse = sum((y - b1 * a - b2 * b) ** 2 for y, a, b in zip(uy, u1, u2))
    return round(max(0.0, min(1.0, 1.0 - sse / syy)), 4)


def weighted_overlap(holdings_a: list[dict], holdings_b: list[dict]) -> float:
    """Weighted capital overlap (%) = sum(min(w_i,A, w_i,B)) across shared ISINs."""
    def _agg(rows: list[dict]) -> dict[str, float]:
        out: dict[str, float] = {}
        for r in rows:
            isin = str(r.get("isin") or "").strip().upper()
            w = float(r.get("weight_pct", r.get("weight", 0.0)) or 0.0)
            if isin and w > 0:
                out[isin] = out.get(isin, 0.0) + w
        return out

    wa, wb = _agg(holdings_a), _agg(holdings_b)
    return round(sum(min(wa[k], wb[k]) for k in set(wa) & set(wb)), 2)
