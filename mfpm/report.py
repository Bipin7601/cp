"""Plain-language reports for monthly plan, yearly review, tax harvest, audit, CAS import and backtest."""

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
    out += [
        f"## Put in {rupees(p['amount'])}",
        "",
        "| Category | Fund (Direct plan, Growth) | AMFI code | Amount |",
        "|---|---|---|---|",
    ]
    for b in p["buys"]:
        tag = " (new)" if b["new"] else ""
        out.append(f"| {sl[b['sleeve']]['label']} | {b['name']}{tag} | {b['code']} | {rupees(b['amount'])} |")
    reasons = [f"- **{b['name']}**: {b['why']}" for b in p["buys"] if b.get("new") and b.get("why")]
    if reasons:
        out += ["", "### Why these new funds", ""] + reasons

    out += ["", "## Where you stand", "", "| Category | Value | Now | Target |", "|---|---|---|---|"]
    for k, s in sl.items():
        v = p["values"][k]
        out.append(f"| {s['label']} | {rupees(v)} | {v / total * 100 if total else 0:.0f}% | {s['target_pct']}% |")
    out.append(f"| **Total** | **{rupees(total)}** | | |")

    if p["score"]:
        s = p["score"]
        out += [
            "",
            "## Is it earning its place?",
            "",
            "| | Value now | Return |",
            "|---|---|---|",
            f"| Your portfolio | {rupees(s['worth'])} | {_pct(s['xirr'])} |",
            f"| Same money in a Nifty 50 index fund | {rupees(s['index_worth'])} | {_pct(s['index_xirr'])} |",
            "",
            f"Net money put in: {rupees(s['invested'])}.",
        ]

    out += ["", "## Needs attention", ""]
    notes: list[str] = []
    for d in p["drift"]:
        months = d.get("sip_months_to_fix")
        m_txt = f" (~{months:.0f} months of SIPs to close)" if months is not None else ""
        notes.append(
            f"- {d['asset'].capitalize()} is {d['actual_pct']:.0f}% of the portfolio against a target of "
            f"{d['target_pct']:g}%{m_txt}. New money is going to underweight categories first."
        )
    for s in p.get("rebalance_sells") or []:
        dest = ", ".join(sl[k]["label"] for k in s["reinvest_into"])
        notes.append(
            f"- **LTCG sell-rebalance suggested ({s['asset']} drift > {cfg.get('sell_rebalance_months', 9)} months of SIPs):** "
            f"Sell {s['units']:.4f} units ({rupees(s['amount'])}) of {s['name']} ({s['code']}) — estimated tax "
            f"{rupees(s['tax'])}, exit load {rupees(s['exit_load'])} — and reinvest into {dest}."
        )
    if p.get("harvest"):
        h = p["harvest"]
        notes.append(
            f"- **March tax-gain harvest opportunity ({h['fy']}):** You can realize {rupees(h['total_gain_harvested'])} "
            f"of tax-free equity LTCG (saving ~{rupees(h['tax_saved'])} future tax). Run `python -m mfpm harvest`."
        )
    for w in p.get("amc_warnings") or []:
        notes.append(f"- {w}")
    if cfg.get("goal_year") and cfg["goal_year"] - int(p["month"][:4]) <= 5:
        notes.append(f"- You need this money in {cfg['goal_year']}. It is time to start moving gradually from equity to safer funds.")
    return "\n".join(out + (notes or ["- Nothing."])) + "\n"


def yearly(rows: list[dict], cfg: dict) -> str:
    out = ["# Half-yearly fund review", ""]
    if not rows:
        return "\n".join(out + ["No holdings recorded yet."]) + "\n"
    for r in rows:
        if r.get("watchlist"):
            out.append(f"- **{r['name']}** is {r['watchlist']}")
            continue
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


def harvest_report(h: dict) -> str:
    out = [
        f"# Tax-free LTCG harvest plan ({h['fy']})",
        "",
        f"- Already realized equity LTCG this FY: {rupees(h['already_realized'])}",
        f"- Remaining ₹1,25,000 Section 112A exemption: {rupees(h['remaining_exemption'])}",
        "",
    ]
    if not h["steps"]:
        out.append("No zero-tax, zero-exit-load FIFO lots available to harvest right now.")
        return "\n".join(out) + "\n"
    out += [
        "| Category | Fund | AMFI code | Units to sell & re-buy | Approx. amount | LTCG realized |",
        "|---|---|---|---|---|---|",
    ]
    for st in h["steps"]:
        out.append(
            f"| {st['sleeve']} | {st['name']} | {st['code']} | {st['units']:.4f} | "
            f"{rupees(st['amount'])} | {rupees(st['gain'])} |"
        )
    out += [
        "",
        f"**Total LTCG harvested:** {rupees(h['total_gain_harvested'])} (₹0 tax, ₹0 exit load). "
        f"**Future LTCG tax saved:** ~{rupees(h['tax_saved'])}.",
        "",
        "Redeem the exact units above and place a matching same-day buy order before 3:00 PM IST "
        "(using your own float or T+2 settlement), then record both legs with `python -m mfpm record`.",
        "Tax figures are estimates; confirm with your broker's capital gains report before acting.",
    ]
    return "\n".join(out) + "\n"


def audit_report(a: dict) -> str:
    out = [f"# Portfolio audit ({a['priced_on']})", "", f"## Fund house concentration ({a['basis']} weights)", ""]
    out += ["| Fund house (AMC) | Share | Status |", "|---|---|---|"]
    for amc, pct in a["amc_share"].items():
        flag = "single-sleeve core" if pct > a["max_amc_pct"] else "OK"
        out.append(f"| {amc} | {pct:.1f}% | {flag} |")

    out += ["", "## Equity overlap & small-cap health", ""]
    out.append("- **Nifty 50 vs Midcap 150:** 0% stock overlap by NSE index construction (ranks 1-50 vs 101-250).")
    if a["style_r2"] is not None:
        r2_status = "FLAG: high large/mid-cap style drift" if a["style_r2"] > a["max_style_r2"] else "OK (distinct small-cap exposure)"
        out.append(f"- **Active Small-Cap 3Y style R² vs Nifty 50 + Midcap 150:** {a['style_r2']:.2f} ({r2_status}).")
    if a["smallcap"]:
        sc = a["smallcap"]
        bits = [f"AUM {rupees(sc['size_cr'] * 1e7 / 1e7)} Cr" if False else f"AUM ₹{sc['size_cr']:,.0f} Cr (cap ₹{sc['max_size_cr']:,.0f} Cr)"]
        if sc.get("beat_pct") is not None:
            bits.append(f"3Y rolling beat {sc['beat_pct']:.0f}%")
        if sc.get("dcr_pct") is not None:
            bits.append(f"downside capture {sc['dcr_pct']:.0f}%")
        if sc.get("ir3") is not None:
            bits.append(f"3Y IR {sc['ir3']:.2f}")
        if sc.get("ir5") is not None:
            bits.append(f"5Y IR {sc['ir5']:.2f}")
        out.append(f"- **Small-Cap pick ({sc['name']}):** " + ", ".join(bits) + ".")

    out += [
        "",
        "## Tax structure check (defensive sleeve)",
        "",
        f"- **Arbitrage (>12m equity LTCG):** {a['arb_ltcg_eff_pct']:.2f}% effective rate (plus shared ₹1,25,000/FY exemption).",
        f"- **Debt / Corporate Bond (Section 50AA slab):** {a['debt_slab_eff_pct']:.2f}% effective rate regardless of holding period.",
    ]
    return "\n".join(out) + "\n"


def cas_report(res: dict) -> str:
    mode = "APPLIED to ledger" if res.get("applied") else "DRY RUN (pass --apply to write to ledger)"
    out = [f"# CAS PDF import ({mode})", ""]
    out.append(f"- New Direct Growth transactions found: **{len(res['new_rows'])}**")
    if res["corrections"]:
        out.append(f"- Recorded purchases or sales corrected to match the statement: **{len(res['corrections'])}**")
    if res["regular_warnings"]:
        out += ["", "## Regular plan warning (commission drag)", ""]
        for w in res["regular_warnings"]:
            out.append(f"- **{w['scheme']}** ({w['isin']}): {w['units']:.4f} units (~{rupees(w['value'])}). Stop new SIPs and switch tax-aware to Direct.")
    if res["reconciliation"]:
        out += ["", "## Unit reconciliation", "", "| Sleeve | Fund | CAS units | Ledger units | Diff | Status |", "|---|---|---|---|---|---|"]
        for r in res["reconciliation"]:
            st = "OK" if r["ok"] else "MISMATCH"
            out.append(f"| {r['sleeve']} | {r['name']} | {r['cas_units']:.4f} | {r['ledger_units']:.4f} | {r['diff_units']:+.4f} | {st} |")
    if res["unmatched"]:
        out += ["", "## Unmatched schemes (skipped)", ""]
        for u in res["unmatched"]:
            out.append(f"- {u['scheme']} ({u.get('isin', '')}): {u['reason']}.")
    return "\n".join(out) + "\n"


def backtest_report(bt: dict) -> str:
    if bt["months"] == 0:
        return "# Backtest\n\nNo overlapping monthly history found.\n"
    out = [
        f"# Portfolio replay ({bt['start']} to {bt['end']}, {bt['months']} months)",
        "",
        f"Invested: **{rupees(bt['invested'])}** (with 0.005% stamp duty and annual March ₹1.25L LTCG harvest).",
        "",
        "| | Pre-tax value | Pre-tax XIRR | Post-tax value | Post-tax XIRR |",
        "|---|---|---|---|---|",
        f"| 5-fund 80/10/10 plan | {rupees(bt['worth'])} | {_pct(bt['xirr'])} | {rupees(bt['post_tax_worth'])} | {_pct(bt['post_tax_xirr'])} |",
        f"| Nifty 50 index only | {rupees(bt['bench_worth'])} | {_pct(bt['bench_xirr'])} | {rupees(bt['bench_post_tax_worth'])} | {_pct(bt['bench_post_tax_xirr'])} |",
        "",
        f"- Worst fall from a peak, checked daily: **{bt['max_dd_pct']:.1f}%** (Nifty 50 only: {bt['bench_max_dd_pct']:.1f}%)",
        f"- March LTCG harvests executed: **{bt['harvest_events']}** ({rupees(bt['total_harvested_gain'])} gains stepped up tax-free)",
        f"- Arbitrage tax saved vs 30%-slab debt fund on same flows: **{rupees(bt['arbitrage_tax_saved_vs_debt'])}**",
        "",
        "Historical replays use today's selected schemes and are estimates only; past returns do not predict future ones.",
    ]
    return "\n".join(out) + "\n"
