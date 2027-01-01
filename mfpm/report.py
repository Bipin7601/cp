"""Plain-language reports."""

from __future__ import annotations


def rupees(x: float) -> str:
    """Indian digit grouping: 1234567 -> ₹12,34,567"""
    s = f"{abs(round(x))}"
    head, tail = s[:-3], s[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return ("-" if round(x) < 0 else "") + "₹" + (head + "," if head else "") + tail


def _pct(x: float | None) -> str:
    return "too early to say" if x is None else f"{x * 100:.1f}% a year"


def monthly(p: dict, cfg: dict) -> str:
    sl, total = cfg["sleeves"], sum(p["values"].values())
    out = [f"# Portfolio plan for {p['month']}", "", f"Prices as of {p['priced_on']}.", ""]
    if p["recorded"]:
        out += ["**This month is already recorded.** The amounts below are for extra money only.", ""]
    out += [f"## Put in {rupees(p['amount'])}", "", "| Category | Fund (Direct plan, Growth) | AMFI code | Amount |", "|---|---|---|---|"]
    out += [f"| {sl[b['sleeve']]['label']} | {b['name']}{' (new)' if b['new'] else ''} | {b['code']} | {rupees(b['amount'])} |" for b in p["buys"]]
    out += ["", "## Where you stand", "", "| Category | Value | Now | Target |", "|---|---|---|---|"]
    for k, s in sl.items():
        v = p["values"][k]
        out.append(f"| {s['label']} | {rupees(v)} | {v / total * 100 if total else 0:.0f}% | {s['target_pct']}% |")
    out.append(f"| **Total** | **{rupees(total)}** | | |")
    if p["score"]:
        s = p["score"]
        out += ["", "## Is it earning its place?", "", "| | Value now | Return |", "|---|---|---|",
                f"| Your portfolio | {rupees(s['worth'])} | {_pct(s['xirr'])} |",
                f"| Same money in a Nifty 50 index fund | {rupees(s['index_worth'])} | {_pct(s['index_xirr'])} |",
                "", f"Net money put in: {rupees(s['invested'])}."]
    out += ["", "## Needs attention", ""]
    notes = [f"- {d['asset'].capitalize()} is {d['actual_pct']:.0f}% of the portfolio against a target of {d['target_pct']:g}%. "
             "New money is already going to the categories below target. Selling to fix it faster would trigger tax." for d in p["drift"]]
    if cfg.get("goal_year") and cfg["goal_year"] - int(p["month"][:4]) <= 5:
        notes.append(f"- You need this money in {cfg['goal_year']}. It is time to start moving from equity to debt.")
    return "\n".join(out + (notes or ["- Nothing."])) + "\n"


def yearly(rows: list[dict], cfg: dict) -> str:
    out = ["# Yearly fund review", ""]
    if not rows:
        return "\n".join(out + ["No holdings recorded yet."]) + "\n"
    for r in rows:
        if not r["reason"]:
            out.append(f"- **{r['name']}**: keep.")
            continue
        out.append(f"- **{r['name']}** {r['reason']}.")
        if not r["best"]:
            continue
        out.append(f"  - Send new money to {r['best']['name']} ({r['best']['code']}) instead. This costs no tax.")
        s = r["sell"]
        bill = f"about {rupees(s['tax'])} tax and up to {rupees(s['exit_load'])} exit load"
        if s["worth_selling"]:
            out.append(f"  - Selling the old units also makes sense: it costs {bill}, repaid in {s['payback_years']:.1f} years.")
        else:
            out.append(f"  - Keep the old units: selling would cost {bill}, which is not clearly worth it.")
    return "\n".join(out) + "\n\nTax figures are estimates. Check exit load and tax before selling.\n"
