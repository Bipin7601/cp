"""Walk-forward pre-tax and post-tax portfolio replay using official daily NAV histories."""

from __future__ import annotations

from bisect import bisect_right
from datetime import date

from . import allocate, config, ledger, returns, tax


def _nav_on_or_before(pts: list[tuple[date, float]], on: date) -> float | None:
    dates = [d for d, _ in pts]
    idx = bisect_right(dates, on) - 1
    return pts[idx][1] if idx >= 0 else None


def _month_dates(start: date, end: date, day: int = 5) -> list[date]:
    out = []
    y, m = start.year, start.month
    while True:
        d = date(y, m, min(day, 28))
        if d > end:
            break
        if d >= start:
            out.append(d)
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _consume_fifo(lots: list[dict], units_to_sell: float) -> None:
    left = units_to_sell
    while left > 0.0005 and lots:
        take = min(left, lots[0]["units"])
        lots[0]["cost"] *= 1.0 - take / lots[0]["units"]
        lots[0]["units"] -= take
        left -= take
        if lots[0]["units"] <= 0.0005:
            lots.pop(0)


def _worst_fall(holdings: list[tuple[date, dict[str, float]]], histories: dict, end: date) -> float:
    """Largest daily fall from a peak, in %. `holdings` is what was owned after each deposit, so deposits never count
    as growth."""
    table = {k: dict(h) for k, h in histories.items()}
    days = sorted(set().union(*table.values()))
    growth = peak = 1.0
    worst = 0.0
    for n, (start, units) in enumerate(holdings):
        stop = holdings[n + 1][0] if n + 1 < len(holdings) else end
        price = {k: _nav_on_or_before(histories[k], start) for k in units}
        base = sum(u * price[k] for k, u in units.items())
        now = growth
        for d in days[bisect_right(days, start):bisect_right(days, stop)]:
            price.update({k: table[k][d] for k in units if d in table[k]})
            now = growth * sum(u * price[k] for k, u in units.items()) / base
            peak = max(peak, now)
            worst = max(worst, (1 - now / peak) * 100.0)
        growth = now
    return worst


def simulate(
    histories: dict[str, list[tuple[date, float]]],
    benchmark_hist: list[tuple[date, float]] | None,
    cfg: dict,
    start: date,
    end: date,
    harvest: bool = True,
) -> dict:
    """Replay monthly contributions with 0.005% stamp duty, optional March ₹1.25L harvest, and liquidation taxes."""
    sleeves = cfg["sleeves"]
    tgts = config.targets(cfg)
    lots_by_sleeve: dict[str, list[dict]] = {k: [] for k in sleeves}
    flows: list[tuple[date, float]] = []

    owned: list[tuple[date, dict[str, float]]] = []
    harvest_events = 0
    total_harvested_gain = 0.0
    realized_ltcg_by_fy: dict[int, float] = {}

    months = _month_dates(start, end)
    for d in months:
        # Value current holdings at latest known NAV on or before d
        values: dict[str, float] = {}
        navs_today: dict[str, float] = {}
        for k in sleeves:
            p = _nav_on_or_before(histories[k], d)
            if p is None:
                continue
            navs_today[k] = p
            values[k] = sum(x["units"] for x in lots_by_sleeve[k]) * p
        if len(navs_today) < len(sleeves):
            continue

        buys = allocate.split(values, tgts, cfg["monthly_amount"], cfg["min_purchase"], cfg["round_to"])
        for k, amt in buys.items():
            price, units = ledger.units_for(amt, d, histories[k])
            lots_by_sleeve[k].append(dict(date=d, units=units, cost=float(amt)))
        flows.append((d, -float(cfg["monthly_amount"])))

        # Optional annual March ₹1.25L tax-free LTCG harvest (sell & same-day re-buy with stamp duty)
        if harvest and d.month == 3:
            fy_key = tax.fy_bounds(d)[0].year
            already = realized_ltcg_by_fy.get(fy_key, 0.0)
            cands = [
                dict(sleeve=k, code=i, name=sleeves[k]["label"], price=navs_today[k],
                     lots=lots_by_sleeve[k], sleeve_cfg=sleeves[k])
                for i, k in enumerate(sleeves, 1)
                if config.tax_class(sleeves[k]) == "equity" and lots_by_sleeve[k]
            ]
            hplan = tax.plan_harvest(cands, d, cfg, realized_ltcg=already)
            for st in hplan["steps"]:
                k = st["sleeve"]
                _consume_fifo(lots_by_sleeve[k], st["units"])
                rebuy_units = st["amount"] * (1.0 - ledger.STAMP_DUTY) / navs_today[k]
                lots_by_sleeve[k].append(dict(date=d, units=rebuy_units, cost=st["amount"]))
                total_harvested_gain += st["gain"]
                realized_ltcg_by_fy[fy_key] = realized_ltcg_by_fy.get(fy_key, 0.0) + st["gain"]
                harvest_events += 1

        owned.append((d, {k: sum(x["units"] for x in lots_by_sleeve[k]) for k in sleeves}))

    if not flows:
        return dict(months=0, invested=0.0, worth=0.0, post_tax_worth=0.0, xirr=None, post_tax_xirr=None)

    end_navs = {k: _nav_on_or_before(histories[k], end) or histories[k][-1][1] for k in sleeves}
    worth = sum(sum(x["units"] for x in lots_by_sleeve[k]) * end_navs[k] for k in sleeves)
    invested = -sum(a for _, a in flows)

    # Terminal liquidation tax across all sleeves (sharing one ₹1.25L equity exemption in final FY)
    final_fy = tax.fy_bounds(end)[0].year
    used_equity_ltcg = realized_ltcg_by_fy.get(final_fy, 0.0)
    terminal_tax = 0.0
    arb_tax_actual = 0.0
    arb_tax_as_debt = 0.0
    for k, s_cfg in sleeves.items():
        res = tax.on_sale(
            lots_by_sleeve[k],
            end_navs[k],
            s_cfg["asset"],
            end,
            cfg,
            already_realized_equity_ltcg=used_equity_ltcg,
            sleeve=s_cfg,
        )
        terminal_tax += res["tax"] + res["exit_load"]
        if config.tax_class(s_cfg) == "equity" and res["long_gain"] > 0:
            used_equity_ltcg += res["long_gain"]
        if k == "arbitrage":
            arb_tax_actual = res["tax"]
            debt_res = tax.on_sale(lots_by_sleeve[k], end_navs[k], "debt", end, cfg, sleeve=dict(s_cfg, tax_class="debt"))
            arb_tax_as_debt = debt_res["tax"]

    post_tax_worth = worth - terminal_tax

    # The same money in the Nifty 50 fund, replayed with the same rules and the same yearly tax harvest.
    bench = None
    if benchmark_hist is not None:
        one = dict(cfg, sleeves={"nifty50": dict(label="Nifty 50 only", target_pct=100, asset="equity")})
        bench = simulate({"nifty50": benchmark_hist}, None, one, start, end, harvest)

    return dict(
        start=flows[0][0].isoformat(),
        end=end.isoformat(),
        months=len(flows),
        invested=round(invested, 2),
        worth=round(worth, 2),
        terminal_tax=round(terminal_tax, 2),
        post_tax_worth=round(post_tax_worth, 2),
        xirr=returns.xirr(flows, worth, end),
        post_tax_xirr=returns.xirr(flows, post_tax_worth, end),
        max_dd_pct=round(_worst_fall(owned, histories, end), 2),
        **({} if bench is None else dict(
            bench_worth=bench["worth"],
            bench_post_tax_worth=bench["post_tax_worth"],
            bench_xirr=bench["xirr"],
            bench_post_tax_xirr=bench["post_tax_xirr"],
            bench_max_dd_pct=bench["max_dd_pct"],
        )),
        harvest_events=harvest_events,
        total_harvested_gain=round(total_harvested_gain, 2),
        arbitrage_tax_saved_vs_debt=round(max(0.0, arb_tax_as_debt - arb_tax_actual), 2),
    )
