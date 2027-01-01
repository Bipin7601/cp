"""Split the month's money, spot drift, and plan tax-aware LTCG sell-rebalances only when SIPs cannot keep up."""

from __future__ import annotations

from datetime import date

from . import tax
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
    """Asset classes further from target than the allowed band, with SIP-months-to-fix diagnostics."""
    total = sum(values.values())
    if total <= 0:
        return []
    actual_val: dict[str, float] = {}
    target_pct: dict[str, float] = {}
    for k, s in cfg["sleeves"].items():
        a = s["asset"]
        actual_val[a] = actual_val.get(a, 0.0) + values.get(k, 0.0)
        target_pct[a] = target_pct.get(a, 0.0) + s["target_pct"]

    monthly = max(1.0, float(cfg["monthly_amount"]))
    out = []
    for a, tp in target_pct.items():
        ap = actual_val[a] / total * 100.0
        if abs(ap - tp) > cfg["drift_band_pct"]:
            target_inr = total * tp / 100.0
            excess_inr = actual_val[a] - target_inr
            out.append(
                dict(
                    asset=a,
                    actual_pct=ap,
                    target_pct=tp,
                    actual_inr=actual_val[a],
                    target_inr=target_inr,
                    excess_inr=excess_inr,
                    sip_months_to_fix=abs(excess_inr) / monthly,
                )
            )
    return out


def plan_rebalance_sells(
    holdings_with_lots: list[dict],
    values: dict[str, float],
    cfg: dict,
    on: date,
    realized_ltcg: float = 0.0,
) -> list[dict]:
    """Suggest LTCG-only, exit-load-free partial sells ONLY when overweight drift exceeds both
    `drift_band_pct` AND `sell_rebalance_months * monthly_amount`.
    """
    total = sum(values.values())
    if total <= 0:
        return []
    threshold_inr = float(cfg.get("sell_rebalance_months", 9)) * float(cfg["monthly_amount"])
    band = float(cfg["drift_band_pct"])
    t = cfg["tax"]

    # Identify underweight destination sleeves
    underweight = [
        k for k, s in cfg["sleeves"].items()
        if total * s["target_pct"] / 100.0 - values.get(k, 0.0) > cfg["min_purchase"]
    ]
    if not underweight:
        return []

    sells: list[dict] = []
    running_ltcg = realized_ltcg

    for d in drift(values, cfg):
        if d["excess_inr"] <= threshold_inr:
            continue
        asset = d["asset"]
        # Trim back to target + half-band to avoid over-trading
        sell_needed = d["actual_inr"] - total * (d["target_pct"] + band / 2.0) / 100.0
        if sell_needed < cfg["min_purchase"]:
            continue

        asset_holdings = sorted(
            [h for h in holdings_with_lots if cfg["sleeves"][h["sleeve"]]["asset"] == asset],
            key=lambda h: h["value"],
            reverse=True,
        )
        for h in asset_holdings:
            if sell_needed < cfg["min_purchase"]:
                break
            s_cfg = cfg["sleeves"][h["sleeve"]]
            tax_kind = s_cfg.get("tax_class", s_cfg["asset"])
            long_months = {"equity": t["equity_long_months"], "gold": t["gold_long_months"]}.get(tax_kind)
            load_months = int(s_cfg.get("exit_load_months", t.get("exit_load_months", 12)))
            price = float(h["price"])

            taken_lots: list[dict] = []
            proceeds = 0.0
            for lot in h["lots"]:
                if sell_needed - proceeds < cfg["min_purchase"]:
                    break
                if long_months and not tax._older_than(lot["date"], on, long_months):
                    break
                if load_months > 0 and not tax._older_than(lot["date"], on, load_months):
                    break
                lot_val = lot["units"] * price
                want = sell_needed - proceeds
                if lot_val <= want:
                    taken_lots.append(dict(lot))
                    proceeds += lot_val
                else:
                    frac = want / lot_val
                    taken_lots.append(dict(date=lot["date"], units=lot["units"] * frac, cost=lot["cost"] * frac))
                    proceeds += want
                    break

            if not taken_lots or proceeds < cfg["min_purchase"]:
                continue

            est = tax.on_sale(taken_lots, price, asset, on, cfg, already_realized_equity_ltcg=running_ltcg, sleeve=s_cfg)
            if tax_kind == "equity" and est["long_gain"] > 0:
                running_ltcg += est["long_gain"]
            units_sold = sum(x["units"] for x in taken_lots)
            sells.append(
                dict(
                    asset=asset,
                    sleeve=h["sleeve"],
                    code=h["code"],
                    name=h["name"],
                    units=round(units_sold, 4),
                    amount=round(proceeds, 2),
                    tax=round(est["tax"], 2),
                    exit_load=round(est["exit_load"], 2),
                    reinvest_into=underweight,
                    sip_months_to_fix=round(d["sip_months_to_fix"], 1),
                )
            )
            sell_needed -= proceeds

    return sells
