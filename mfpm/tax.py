"""Statutory Indian MF tax engine (FY 2026-27): LTCG/STCG, surcharge cap, cess, exit load & March harvester."""

from __future__ import annotations

from datetime import date


def _older_than(bought: date, on: date, months: int) -> bool:
    y, m = divmod(bought.year * 12 + bought.month - 1 + months, 12)
    return (on.year, on.month, on.day) > (y, m + 1, bought.day)


def fy_bounds(on: date) -> tuple[date, date]:
    """Indian Financial Year (April 1 to March 31) containing `on`."""
    if on.month >= 4:
        return date(on.year, 4, 1), date(on.year + 1, 3, 31)
    return date(on.year - 1, 4, 1), date(on.year, 3, 31)


def _tax_multiplier(tax_kind: str, cfg: dict) -> float:
    """Combined surcharge and cess multiplier. Section 111A/112A caps equity CG surcharge at 15%."""
    t = cfg["tax"]
    surcharge = float(t.get("surcharge_pct", 0.0))
    if tax_kind == "equity":
        surcharge = min(surcharge, float(t.get("equity_surcharge_cap_pct", 15.0)))
    return (1.0 + surcharge / 100.0) * (1.0 + float(t["cess_pct"]) / 100.0)


def on_sale(
    lots: list[dict],
    price: float,
    asset: str,
    on: date,
    cfg: dict,
    already_realized_equity_ltcg: float = 0.0,
    sleeve: dict | None = None,
) -> dict:
    """Estimate tax and exit load for selling `lots` at `price`."""
    t, slab = cfg["tax"], cfg["tax_slab_pct"]
    tax_kind = sleeve.get("tax_class", asset) if sleeve else asset
    load_months = int(sleeve.get("exit_load_months", t.get("exit_load_months", 12))) if sleeve else int(t.get("exit_load_months", 12))
    load_pct = float(sleeve.get("exit_load_pct", t["exit_load_pct"])) if sleeve else float(t["exit_load_pct"])

    long_gain = short_gain = load = 0.0
    long_months = {"equity": t["equity_long_months"], "gold": t["gold_long_months"]}.get(tax_kind)
    for x in lots:
        gain = x["units"] * price - x["cost"]
        if long_months and _older_than(x["date"], on, long_months):
            long_gain += gain
        else:
            short_gain += gain
        if load_months > 0 and not _older_than(x["date"], on, load_months):
            load += x["units"] * price * load_pct / 100.0

    raw_long, raw_short = long_gain, short_gain
    if short_gain < 0:                  # short-term loss offsets long-term gain, not the reverse
        long_gain, short_gain = long_gain + short_gain, 0.0

    if tax_kind == "equity":
        exempt_left = max(0.0, float(t["equity_ltcg_exempt"]) - max(0.0, float(already_realized_equity_ltcg)))
        due = max(0.0, long_gain - exempt_left) * t["equity_ltcg_pct"] + short_gain * t["equity_stcg_pct"]
    elif tax_kind == "gold":
        due = max(0.0, long_gain) * t["gold_ltcg_pct"] + short_gain * slab
    else:
        due = short_gain * slab

    return dict(
        tax=max(0.0, due) / 100.0 * _tax_multiplier(tax_kind, cfg),
        exit_load=load,
        long_gain=raw_long,
        short_gain=raw_short,
    )


def realized_fy_equity_ltcg(rows: list[dict], sleeves_cfg: dict, on: date, equity_long_months: int = 12) -> float:
    """Realized long-term gains on equity-taxed schemes sold during the current Indian FY."""
    fy_start, fy_end = fy_bounds(on)
    by_code: dict[int, list[dict]] = {}
    realized = 0.0

    for r in sorted(rows, key=lambda x: x["date"]):
        code = r["code"]
        lots = by_code.setdefault(code, [])
        if r["type"] == "buy":
            lots.append(dict(date=r["date"], units=r["units"], cost=r["amount"]))
            continue

        sleeve = sleeves_cfg.get(r["sleeve"], {})
        tax_kind = sleeve.get("tax_class", sleeve.get("asset", "equity"))
        in_fy = fy_start <= r["date"] <= fy_end and tax_kind == "equity"
        price = r["amount"] / r["units"] if r["units"] > 0 else 0.0
        left = r["units"]
        while left > 0.0005 and lots:
            take = min(left, lots[0]["units"])
            cost_part = lots[0]["cost"] * (take / lots[0]["units"])
            if in_fy and _older_than(lots[0]["date"], r["date"], equity_long_months):
                realized += take * price - cost_part
            lots[0]["cost"] -= cost_part
            lots[0]["units"] -= take
            left -= take
            if lots[0]["units"] <= 0.0005:
                lots.pop(0)
    return realized


def plan_harvest(
    candidates: list[dict],
    on: date,
    cfg: dict,
    realized_ltcg: float = 0.0,
) -> dict:
    """Plan FIFO tax-free LTCG harvesting up to ₹1.25L/FY with ₹0 STCG and ₹0 exit load.

    Each candidate dict: {sleeve, code, name, price, lots, sleeve_cfg}.
    """
    t = cfg["tax"]
    fy_start, fy_end = fy_bounds(on)
    exempt = float(t["equity_ltcg_exempt"])
    buf = float(t.get("harvest_buffer_inr", 2000))
    remaining_exemption = max(0.0, exempt - max(0.0, realized_ltcg))
    budget = max(0.0, exempt - buf - max(0.0, realized_ltcg))
    long_months = int(t["equity_long_months"])

    steps: list[dict] = []
    total_gain = 0.0
    total_amount = 0.0

    for c in candidates:
        if budget < 1.0:
            break
        s_cfg = c["sleeve_cfg"]
        if s_cfg.get("tax_class", s_cfg["asset"]) != "equity":
            continue
        load_months = int(s_cfg.get("exit_load_months", t.get("exit_load_months", 12)))
        price = float(c["price"])

        u_take = g_take = 0.0
        for lot in c["lots"]:
            if budget < 1.0:
                break
            # Strictly FIFO: stop at the first short-term, exit-load, or non-profitable lot.
            if not _older_than(lot["date"], on, long_months):
                break
            if load_months > 0 and not _older_than(lot["date"], on, load_months):
                break
            gain = lot["units"] * price - lot["cost"]
            if gain <= 0:
                break
            if gain <= budget:
                u_take += lot["units"]
                g_take += gain
                budget -= gain
            else:
                frac = budget / gain
                u_take += lot["units"] * frac
                g_take += budget
                budget = 0.0
                break

        amt = u_take * price
        if amt >= 500.0 and g_take > 0:
            steps.append(
                dict(
                    sleeve=c["sleeve"],
                    code=c["code"],
                    name=c["name"],
                    units=round(u_take, 4),
                    amount=round(amt, 2),
                    gain=round(g_take, 2),
                )
            )
            total_gain += g_take
            total_amount += amt

    eff_ltcg_rate = (float(t["equity_ltcg_pct"]) / 100.0) * _tax_multiplier("equity", cfg)
    return dict(
        fy=f"FY {fy_start.year}-{str(fy_end.year)[-2:]}",
        already_realized=round(realized_ltcg, 2),
        remaining_exemption=round(remaining_exemption, 2),
        total_amount=round(total_amount, 2),
        total_gain_harvested=round(total_gain, 2),
        tax_saved=round(total_gain * eff_ltcg_rate, 2),
        steps=steps,
    )
