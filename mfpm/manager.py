"""Puts the pieces together: monthly plan, ledger, yearly review, tax harvest, CAS import, audit & backtest."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from . import allocate, amfi, backtest, cas, config, ledger, quant, returns, select, tax
from .errors import DataError


class Manager:
    def __init__(self, cfg: dict, today: date, folder: str | Path | None = None):
        self.cfg, self.today = cfg, today
        self.folder = Path(folder or ledger.private_dir())
        self.book = ledger.Ledger(self.folder)
        self.prices = amfi.prices()
        self.priced_on = amfi.latest_date(self.prices)
        amfi.check_fresh(self.priced_on, today, cfg["max_nav_age_days"])

    # --- what you hold -----------------------------------------------------------------
    def holdings(self) -> list[dict]:
        info, out = self.book.info(), []
        for code, units in self.book.units().items():
            row = self.prices.get(code)
            if row is None:
                raise DataError(
                    f"{info[code]['name']} ({code}) is no longer in AMFI's price list. It may have been "
                    "merged or renamed. Check with the fund house, then update the ledger."
                )
            if info[code]["sleeve"] not in self.cfg["sleeves"]:
                raise DataError(
                    f"{info[code]['name']} is recorded under '{info[code]['sleeve']}', which is not in config/plan.yaml."
                )
            amfi.check_fresh(row["date"], self.today, self.cfg["max_nav_age_days"])
            out.append(
                dict(
                    code=code,
                    units=units,
                    price=row["nav"],
                    value=units * row["nav"],
                    amc=amfi.amc_of(row),
                    **info[code],
                )
            )
        return out

    # --- which fund each sleeve buys ---------------------------------------------------
    def _choices(self) -> dict[str, int]:
        f = self.folder / "choices.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}

    def set_choice(self, sleeve: str, code: int) -> str:
        """Use this fund for future purchases in a sleeve. Existing units are not touched."""
        if sleeve not in self.cfg["sleeves"]:
            raise DataError(f"Unknown sleeve '{sleeve}'. Use one of: {', '.join(self.cfg['sleeves'])}.")
        row = self.prices.get(code)
        if row is None or not amfi.is_direct_growth(row):
            raise DataError(f"{code} is not a direct growth plan in AMFI's price list.")
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "choices.json").write_text(
            json.dumps(self._choices() | {sleeve: code}, indent=1), encoding="utf-8"
        )
        return row["name"]

    def _universe(self, sleeve: dict) -> list[dict]:
        src = sleeve["source"]
        return amfi.performance(src["category"], src["sub_category"], self.priced_on)

    def _amc_of_candidate(self, fund: dict) -> str:
        try:
            code = amfi.find_code(self.prices, fund["name"], fund["nav"])
            return amfi.amc_of(self.prices[code])
        except DataError:
            return amfi.amc_of(fund["name"])

    def _quant_metrics(self, candidates: list[dict], sleeve: dict) -> dict[str, dict]:
        rule = sleeve["rule"]
        proxy = sleeve.get("benchmark_proxy_code")
        if rule != "arbitrage" and not proxy:
            return {}
        bench_hist = None
        if proxy:
            try:
                bench_hist = amfi.history(int(sleeve["benchmark_proxy_code"]))
            except DataError:
                bench_hist = None

        def _one(f: dict) -> tuple[str, dict]:
            try:
                code = amfi.find_code(self.prices, f["name"], f["nav"])
                hist = amfi.history(code)
            except DataError:
                return f["name"], {}
            m: dict = {}
            if bench_hist:
                rb = quant.rolling_beat_rate(hist, bench_hist)
                if rb:
                    m.update(rb)
                dr = quant.downside_risk(hist, bench_hist)
                if dr:
                    m.update(dr)
            elif rule == "arbitrage":
                neg = quant.negative_window_share(hist)
                if neg is not None:
                    m["neg_90d_share"] = neg
            return f["name"], m

        with ThreadPoolExecutor(5) as pool:
            return dict(pool.map(_one, candidates))

    def _best(self, sleeve: dict, used_amc_pct: dict[str, float] | None = None) -> dict:
        cands = select.eligible(self._universe(sleeve), sleeve)
        relaxed = False
        if used_amc_pct is not None and self.cfg.get("max_amc_pct"):
            cands, relaxed = select.filter_by_amc(
                cands, sleeve, used_amc_pct, self._amc_of_candidate, self.cfg["max_amc_pct"]
            )
        kind = sleeve.get("cost_kind", "ter")
        costs_of = lambda ns: amfi.costs(ns, self.priced_on, kind=kind) if kind != "ter" else amfi.costs(ns, self.priced_on)
        metrics_of = lambda cs: self._quant_metrics(cs, sleeve)
        f = select.choose(cands, sleeve, costs_of, metrics_of=metrics_of)
        code = amfi.find_code(self.prices, f["name"], f["nav"])
        return dict(f, code=code, amc=amfi.amc_of(self.prices[code]), amc_cap_relaxed=relaxed)

    def _resolve_sleeves(self, held: list[dict]) -> tuple[dict[str, dict], list[str]]:
        """Resolve active fund per sleeve in descending target weight order while tracking AMC limits."""
        used_amc: dict[str, float] = {}
        resolved: dict[str, dict] = {}
        warnings: list[str] = []
        choices = self._choices()

        # First record AMC share of already-chosen or already-held sleeves
        ordered = sorted(self.cfg["sleeves"].items(), key=lambda kv: kv[1]["target_pct"], reverse=True)
        for key, s in ordered:
            code = choices.get(key)
            if code is None:
                mine = [h for h in held if h["sleeve"] == key]
                code = max(mine, key=lambda h: h["last"])["code"] if mine else None
            if code is not None:
                if code not in self.prices:
                    raise DataError(f"The fund chosen for {key} ({code}) is no longer priced by AMFI.")
                amc = amfi.amc_of(self.prices[code])
                used_amc[amc] = used_amc.get(amc, 0.0) + s["target_pct"]
                resolved[key] = dict(code=code, name=self.prices[code]["name"], amc=amc, new=False)

        for key, s in ordered:
            if key in resolved:
                continue
            best = self._best(s, used_amc_pct=used_amc)
            amc = best["amc"]
            used_amc[amc] = used_amc.get(amc, 0.0) + s["target_pct"]
            if best.get("amc_cap_relaxed"):
                warnings.append(f"AMC cap ({self.cfg.get('max_amc_pct')}%) had to be relaxed for {s['label']} ({amc}).")
            resolved[key] = dict(code=best["code"], name=best["name"], amc=amc, new=True, why=best.get("_why", ""))
        return resolved, warnings

    def fund_for(self, key: str, held: list[dict]) -> dict:
        """Your explicit choice, else the fund you already buy, else the best one under the rules."""
        code = self._choices().get(key)
        if code is None:
            mine = [h for h in held if h["sleeve"] == key]
            code = max(mine, key=lambda h: h["last"])["code"] if mine else None
        if code is not None:
            if code not in self.prices:
                raise DataError(f"The fund chosen for {key} ({code}) is no longer priced by AMFI.")
            return dict(code=code, name=self.prices[code]["name"], new=False)
        best = self._best(self.cfg["sleeves"][key])
        return dict(code=best["code"], name=best["name"], new=True, why=best.get("_why", ""))

    # --- this month --------------------------------------------------------------------
    def plan(self, amount: int | None = None) -> dict:
        cfg, month = self.cfg, f"{self.today:%Y-%m}"
        held = self.holdings()
        values = {k: sum(h["value"] for h in held if h["sleeve"] == k) for k in cfg["sleeves"]}
        amount = amount or cfg["monthly_amount"]
        money = allocate.split(values, config.targets(cfg), amount, cfg["min_purchase"], cfg["round_to"])

        resolved, amc_warnings = self._resolve_sleeves(held)
        buys = [dict(sleeve=k, amount=money[k], **resolved[k]) for k in cfg["sleeves"] if k in money]

        rows = self.book.rows()
        realized = tax.realized_fy_equity_ltcg(rows, cfg["sleeves"], self.today, cfg["tax"]["equity_long_months"])
        held_with_lots = [dict(h, lots=self.book.lots(h["code"])) for h in held]
        rebalance_sells = allocate.plan_rebalance_sells(held_with_lots, values, cfg, self.today, realized_ltcg=realized)

        harvest_note = None
        if self.today.month in (2, 3) and held:
            hp = self.harvest()
            if hp["total_gain_harvested"] >= 5000:
                harvest_note = hp

        out = dict(
            month=month,
            priced_on=self.priced_on.isoformat(),
            amount=amount,
            buys=buys,
            values=values,
            holdings=held,
            drift=allocate.drift(values, cfg),
            rebalance_sells=rebalance_sells,
            harvest=harvest_note,
            amc_warnings=amc_warnings,
            recorded=any(r["plan_month"] == month for r in rows),
            score=None,
        )
        flows = self.book.flows()
        if flows:
            worth = sum(values.values())
            index = returns.same_money_in(flows, amfi.history(cfg["benchmark_code"]))
            out["score"] = dict(
                invested=-sum(a for _, a in flows),
                worth=worth,
                index_worth=index,
                xirr=returns.xirr(flows, worth, self.priced_on),
                index_xirr=returns.xirr(flows, index, self.priced_on),
            )
        self.folder.mkdir(parents=True, exist_ok=True)
        keep = {k: out[k] for k in ("month", "amount", "buys")}
        if not out["recorded"]:
            (self.folder / f"plan-{month}.json").write_text(
                json.dumps(keep, indent=1, ensure_ascii=False), encoding="utf-8"
            )
        return out

    def confirm(self, month: str, on: date) -> list[dict]:
        """Record a month's plan as bought. All of it, or none of it."""
        f = self.folder / f"plan-{month}.json"
        if not f.exists():
            raise DataError(f"There is no saved plan for {month}.")
        buys = json.loads(f.read_text(encoding="utf-8"))["buys"]
        gone = sorted({b["sleeve"] for b in buys} - set(self.cfg["sleeves"]))
        if gone:
            raise DataError(f"The saved plan for {month} uses categories no longer in config/plan.yaml: {', '.join(gone)}. "
                            "Run `plan` again, or use `record` for what you actually bought.")
        rows = [self._row(b["sleeve"], b["code"], b["name"], "buy", b["amount"], on) for b in buys]
        self.book.add(rows, plan_month=month)
        return rows

    def record(self, sleeve: str, code: int, kind: str, amount: float, on: date, units: float | None = None) -> dict:
        if sleeve not in self.cfg["sleeves"]:
            raise DataError(f"Unknown sleeve '{sleeve}'. Use one of: {', '.join(self.cfg['sleeves'])}.")
        if code not in self.prices:
            raise DataError(f"{code} is not in AMFI's price list.")
        row = self._row(sleeve, code, self.prices[code]["name"], kind, amount, on, units)
        self.book.add([row])
        return row

    def _row(self, sleeve, code, name, kind, amount, on, units=None) -> dict:
        if on > self.today:
            raise DataError("The date is in the future.")
        if units is None:
            price, units = ledger.units_for(amount, on, amfi.history(code))
            if kind == "sell":
                units = amount / price
        return dict(date=on, sleeve=sleeve, code=code, name=name, type=kind, amount=float(amount), units=units)

    # --- half-yearly review (Jan & Jul) with 2-strike active watchlist -----------------
    @staticmethod
    def _half_period(on: date) -> str:
        return f"{on.year}-H{1 if on.month <= 6 else 2}"

    @staticmethod
    def _prev_half(period: str) -> str:
        year_s, half_s = period.split("-H")
        year = int(year_s)
        return f"{year}-H1" if half_s == "2" else f"{year - 1}-H2"

    def _watchlist(self) -> dict[str, list[str]]:
        f = self.folder / "watchlist.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}

    def _save_watchlist(self, wl: dict[str, list[str]]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "watchlist.json").write_text(json.dumps(wl, indent=1), encoding="utf-8")

    def review(self) -> list[dict]:
        out = []
        rows = self.book.rows()
        realized = tax.realized_fy_equity_ltcg(rows, self.cfg["sleeves"], self.today, self.cfg["tax"]["equity_long_months"])
        wl = self._watchlist()
        wl_dirty = False
        cur_period = self._half_period(self.today)
        needed_strikes = int(self.cfg["review"].get("active_watchlist_strikes", 2))

        for h in self.holdings():
            s = self.cfg["sleeves"][h["sleeve"]]
            live = [
                f for f in self._universe(s)
                if abs((f["nav"] or 0) / h["price"] - 1) < 0.001
                and amfi._norm(f["name"]) == amfi._norm(h["name"])
            ]
            if not live:
                out.append(dict(h, reason="could not be found in AMFI's performance data, so it was not reviewed", watchlist=None, best=None))
                continue
            best = self._best(s)
            held_metrics = self._quant_metrics([live[0]], s).get(live[0]["name"]) if s.get("benchmark_proxy_code") else None
            held_cost = None
            if s["rule"] == "arbitrage":
                kind_c = s.get("cost_kind", "ter")
                cost_map = amfi.costs([live[0]["name"]], self.priced_on, kind=kind_c) if kind_c != "ter" else amfi.costs([live[0]["name"]], self.priced_on)
                held_cost = cost_map.get(live[0]["name"])

            if best["code"] == h["code"] and (live[0]["size_cr"] or 0) >= s["min_size_cr"] / 2:
                reason, kind = None, None
            else:
                reason, kind = select.review_fund_detailed(
                    live[0], best, s, self.cfg["review"], held_metrics=held_metrics, held_cost=held_cost
                )

            key = str(h["code"])
            if reason is None:
                if key in wl:
                    wl.pop(key, None)
                    wl_dirty = True
                out.append(dict(h, reason=None, watchlist=None, best=None))
                continue

            if kind == "performance" and needed_strikes > 1:
                prev = [p for p in wl.get(key, []) if isinstance(p, str)]
                if prev and prev[-1] == cur_period:
                    streak = prev
                elif prev and prev[-1] == self._prev_half(cur_period):
                    streak = prev + [cur_period]
                else:
                    streak = [cur_period]
                if wl.get(key) != streak:
                    wl[key] = streak
                    wl_dirty = True
                if len(streak) < needed_strikes:
                    note = (
                        f"on 6-month watchlist (strike {len(streak)} of {needed_strikes}, {cur_period}) "
                        f"because it {reason}. Keep current SIPs and re-check next half-year."
                    )
                    out.append(dict(h, reason=None, watchlist=note, best=best))
                    continue
                reason = f"{reason} (confirmed across {len(streak)} consecutive half-yearly checks: {', '.join(streak)})"

            row = dict(h, reason=reason, watchlist=None, best=best)
            row["sell"] = self._sell_case(h, live[0], best, s, realized)
            out.append(row)

        if wl_dirty:
            self._save_watchlist(wl)
        return out

    def _sell_case(self, h: dict, mine: dict, best: dict, sleeve: dict, realized_ltcg: float = 0.0) -> dict:
        c = tax.on_sale(
            self.book.lots(h["code"]),
            h["price"],
            sleeve["asset"],
            self.today,
            self.cfg,
            already_realized_equity_ltcg=realized_ltcg,
            sleeve=sleeve,
        )
        bill, payback = c["tax"] + c["exit_load"], None
        gap_pct = None
        if sleeve["rule"] == "tracking" and None not in (select.shortfall(mine), select.shortfall(best)):
            gap_pct = select.shortfall(mine) - select.shortfall(best)
        elif sleeve["rule"] == "arbitrage" and None not in (select.avg_net_return(mine), select.avg_net_return(best)):
            gap_pct = select.avg_net_return(best) - select.avg_net_return(mine)
        if gap_pct is not None and gap_pct > 0:
            yearly = h["value"] * gap_pct / 100.0
            payback = bill / yearly if yearly > 0 else None
        ok = payback is not None and payback <= self.cfg["review"]["max_payback_years"]
        return dict(c, payback_years=payback, worth_selling=ok)

    # --- March ₹1.25L tax-free LTCG harvest --------------------------------------------
    def harvest(self) -> dict:
        held = self.holdings()
        rows = self.book.rows()
        realized = tax.realized_fy_equity_ltcg(rows, self.cfg["sleeves"], self.today, self.cfg["tax"]["equity_long_months"])
        cands = [
            dict(
                sleeve=h["sleeve"],
                code=h["code"],
                name=h["name"],
                price=h["price"],
                lots=self.book.lots(h["code"]),
                sleeve_cfg=self.cfg["sleeves"][h["sleeve"]],
            )
            for h in held
            if config.tax_class(self.cfg["sleeves"][h["sleeve"]]) == "equity"
        ]
        return tax.plan_harvest(cands, self.today, self.cfg, realized_ltcg=realized)

    # --- portfolio governance, overlap & tax audit -------------------------------------
    def audit(self) -> dict:
        held = self.holdings()
        resolved, _ = self._resolve_sleeves(held)
        total = sum(h["value"] for h in held)

        # AMC concentration (actual if holdings exist, else target)
        amc_share: dict[str, float] = {}
        if total > 0:
            for h in held:
                amc_share[h["amc"]] = amc_share.get(h["amc"], 0.0) + h["value"] / total * 100.0
        else:
            for k, s in self.cfg["sleeves"].items():
                amc = resolved[k]["amc"]
                amc_share[amc] = amc_share.get(amc, 0.0) + s["target_pct"]

        # Style R² overlap check for Active Small-Cap vs Nifty 50 + Midcap 150
        style_r2_val = None
        if all(k in resolved for k in ("smallcap", "nifty50", "midcap")):
            try:
                style_r2_val = quant.style_r2(
                    amfi.history(resolved["smallcap"]["code"]),
                    amfi.history(resolved["nifty50"]["code"]),
                    amfi.history(resolved["midcap"]["code"]),
                )
            except DataError:
                style_r2_val = None

        # Small-cap AUM & rolling/DCR diagnostics
        small_diag = None
        if "smallcap" in resolved:
            s_cfg = self.cfg["sleeves"]["smallcap"]
            sc_code = resolved["smallcap"]["code"]
            sc_name = resolved["smallcap"]["name"]
            match = [
                f for f in self._universe(s_cfg)
                if amfi._norm(f["name"]) == amfi._norm(sc_name)
            ]
            if match:
                m = self._quant_metrics([match[0]], s_cfg).get(match[0]["name"], {})
                small_diag = dict(
                    name=sc_name,
                    code=sc_code,
                    size_cr=match[0]["size_cr"],
                    max_size_cr=s_cfg.get("max_size_cr"),
                    ir3=(match[0].get("ir") or {}).get(3),
                    ir5=(match[0].get("ir") or {}).get(5),
                    beat_pct=m.get("beat_pct"),
                    dcr_pct=m.get("dcr_pct"),
                    sortino=m.get("sortino"),
                )

        # Effective tax rates comparison: Arbitrage vs Debt
        eq_mult = tax._tax_multiplier("equity", self.cfg)
        debt_mult = tax._tax_multiplier("debt", self.cfg)
        arb_ltcg_eff = self.cfg["tax"]["equity_ltcg_pct"] * eq_mult
        debt_slab_eff = self.cfg["tax_slab_pct"] * debt_mult

        return dict(
            priced_on=self.priced_on.isoformat(),
            basis="holdings" if total > 0 else "target",
            amc_share=dict(sorted(amc_share.items(), key=lambda kv: kv[1], reverse=True)),
            max_amc_pct=self.cfg.get("max_amc_pct", 35),
            style_r2=style_r2_val,
            max_style_r2=self.cfg["sleeves"].get("smallcap", {}).get("max_style_r2", 0.88),
            smallcap=small_diag,
            arb_ltcg_eff_pct=round(arb_ltcg_eff, 2),
            debt_slab_eff_pct=round(debt_slab_eff, 2),
            resolved=resolved,
        )

    # --- offline CAMS/KFintech CAS PDF import ------------------------------------------
    def import_cas(self, pdf_path: str | Path, password: str, apply: bool = False) -> dict:
        res = cas.inspect_cas(pdf_path, password, self.prices, self.cfg, self.book.rows(), choices=self._choices())
        res["applied"] = False
        if apply and (res["new_rows"] or res["corrections"]):
            bad = [r["name"] for r in res["reconciliation"] if not r["ok"]]
            if bad:
                raise DataError(f"The statement does not match the ledger for {', '.join(bad)}. Nothing was saved. "
                                "Run it again without --apply to see the difference.")
            self.book.correct(res["corrections"], res["new_rows"])
            res["applied"] = True
        return res

    # --- walk-forward post-tax backtest ------------------------------------------------
    def backtest(self, years: int = 7, harvest: bool = True) -> dict:
        held = self.holdings()
        resolved, _ = self._resolve_sleeves(held)
        histories = {k: amfi.history(resolved[k]["code"]) for k in self.cfg["sleeves"]}
        bench = amfi.history(self.cfg["benchmark_code"])
        earliest = max(h[0][0] for h in [*histories.values(), bench])
        wanted_start = self.priced_on - timedelta(days=int(years * 365.25))
        start = max(earliest, wanted_start)
        sim = backtest.simulate(histories, bench, self.cfg, start, self.priced_on, harvest=harvest)
        sim["funds"] = {k: dict(code=resolved[k]["code"], name=resolved[k]["name"]) for k in self.cfg["sleeves"]}
        return sim
