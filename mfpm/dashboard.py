"""One shareable page on what has been bought. Built only from the ledger, the saved plan and published prices."""

from __future__ import annotations

import json
from bisect import bisect_right
from datetime import date
from pathlib import Path

from . import amfi, returns
from .ledger import units_for

TEMPLATE = Path(__file__).with_name("dashboard.html")
MAX_POINTS = 400


def build(m) -> dict:
    sleeves, rows, held = m.cfg["sleeves"], m.book.rows(), m.holdings()
    flows = m.book.flows()
    worth = sum(h["value"] for h in held)
    net = lambda code: sum(r["amount"] if r["type"] == "buy" else -r["amount"] for r in rows if r["code"] == code)
    order = list(sleeves)
    funds = [
        dict(sleeve=h["sleeve"], name=h["name"], put_in=net(h["code"]), worth=h["value"], share=h["value"] / worth * 100)
        for h in sorted(held, key=lambda h: order.index(h["sleeve"]))
    ]
    out = dict(
        priced_on=m.priced_on.isoformat(),
        sleeves={k: dict(label=s["label"], target=s["target_pct"]) for k, s in sleeves.items()},
        monthly=m.cfg["monthly_amount"],
        put_in=-sum(a for _, a in flows),
        worth=worth,
        funds=funds,
        purchases=[
            dict(date=r["date"].isoformat(), sleeve=r["sleeve"], name=r["name"], type=r["type"], amount=r["amount"], units=r["units"])
            for r in reversed(rows)
        ],
        series=[],
        plan=_plan(m, rows),
    )
    if flows:
        index = amfi.history(m.cfg["benchmark_code"])
        index_worth = returns.same_money_in(flows, index)
        out.update(
            index_worth=index_worth,
            xirr=returns.xirr(flows, worth, m.priced_on),
            index_xirr=returns.xirr(flows, index_worth, m.priced_on),
            series=_series(rows, index, worth, index_worth, m.priced_on),
        )
    return out


def _plan(m, rows: list[dict]) -> dict | None:
    """This month's saved plan, until it is recorded as bought."""
    month = f"{m.today:%Y-%m}"
    f = m.folder / f"plan-{month}.json"
    if not f.exists() or any(r["plan_month"] == month for r in rows):
        return None
    p = json.loads(f.read_text(encoding="utf-8"))
    return dict(month=month, amount=p["amount"], buys=[{k: b[k] for k in ("sleeve", "name", "amount")} for b in p["buys"]])


def _series(rows: list[dict], index: list, worth: float, index_worth: float, end: date) -> list[list]:
    """[date, worth, money put in, same money in the Nifty 50 fund] for each priced day since the first purchase."""
    prices = {c: amfi.history(c) for c in {r["code"] for r in rows}}
    days_of = {c: [d for d, _ in h] for c, h in prices.items()}
    index_days = [d for d, _ in index]
    at = lambda hist, days, d: hist[max(0, bisect_right(days, d) - 1)][1]
    moves = []
    for r in rows:
        buy = r["type"] == "buy"
        price, units = units_for(r["amount"], r["date"], index)
        moves.append((r, 1 if buy else -1, units if buy else r["amount"] / price))

    days = [d for d in index_days if rows[0]["date"] < d < end]
    days = [rows[0]["date"]] + days[:: max(1, -(-len(days) // MAX_POINTS))]
    out = []
    for d in days:
        done = [x for x in moves if x[0]["date"] <= d]
        out.append([
            d.isoformat(),
            round(sum(s * r["units"] * at(prices[r["code"]], days_of[r["code"]], d) for r, s, _ in done), 2),
            round(sum(s * r["amount"] for r, s, _ in done), 2),
            round(sum(s * u for _, s, u in done) * at(index, index_days, d), 2),
        ])
    if end > rows[0]["date"]:
        out.append([end.isoformat(), worth, sum(s * r["amount"] for r, s, _ in moves), index_worth])
    return out


def page(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return TEMPLATE.read_text(encoding="utf-8").replace("__DATA__", blob)
