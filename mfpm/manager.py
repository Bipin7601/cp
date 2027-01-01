"""Puts the pieces together: this month's plan, recording it, and the yearly fund review."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from . import allocate, amfi, config, ledger, returns, select, tax
from .errors import DataError


class Manager:
    def __init__(self, cfg: dict, today: date, folder: str | Path | None = None):
        self.cfg, self.today = cfg, today
        self.folder = Path(folder or ledger.private_dir())
        self.book = ledger.Ledger(self.folder)
        self.prices = amfi.prices()
        self.priced_on = amfi.latest_date(self.prices)
        amfi.check_fresh(self.priced_on, today, cfg["max_nav_age_days"])

    # --- what you hold ---
    def holdings(self) -> list[dict]:
        info, out = self.book.info(), []
        for code, units in self.book.units().items():
            row = self.prices.get(code)
            if row is None:
                raise DataError(f"{info[code]['name']} ({code}) is no longer in AMFI's price list. It may have been "
                                "merged or renamed. Check with the fund house, then update the ledger.")
            if info[code]["sleeve"] not in self.cfg["sleeves"]:
                raise DataError(f"{info[code]['name']} is recorded under '{info[code]['sleeve']}', which is not in config/plan.yaml.")
            amfi.check_fresh(row["date"], self.today, self.cfg["max_nav_age_days"])
            out.append(dict(code=code, units=units, price=row["nav"], value=units * row["nav"], **info[code]))
        return out

    # --- which fund each sleeve buys ---
    def _choices(self) -> dict[str, int]:
        f = self.folder / "choices.json"
        return json.loads(f.read_text()) if f.exists() else {}

    def set_choice(self, sleeve: str, code: int) -> str:
        """Use this fund for future purchases in a sleeve. Existing units are not touched."""
        if sleeve not in self.cfg["sleeves"]:
            raise DataError(f"Unknown sleeve '{sleeve}'. Use one of: {', '.join(self.cfg['sleeves'])}.")
        row = self.prices.get(code)
        if row is None or "direct" not in row["plan"].lower() or "idcw" in row["option"].lower():
            raise DataError(f"{code} is not a direct growth plan in AMFI's price list.")
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / "choices.json").write_text(json.dumps(self._choices() | {sleeve: code}, indent=1))
        return row["name"]

    def _universe(self, sleeve: dict) -> list[dict]:
        src = sleeve["source"]
        return amfi.performance(src["category"], src["sub_category"], self.priced_on)

    def _best(self, sleeve: dict) -> dict:
        names = lambda ns: amfi.costs(ns, self.priced_on)
        f = select.choose(select.eligible(self._universe(sleeve), sleeve), sleeve, names)
        return dict(f, code=amfi.find_code(self.prices, f["name"], f["nav"]))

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
        return dict(code=best["code"], name=best["name"], new=True)

    # --- this month ---
    def plan(self, amount: int | None = None) -> dict:
        cfg, month = self.cfg, f"{self.today:%Y-%m}"
        held = self.holdings()
        values = {k: sum(h["value"] for h in held if h["sleeve"] == k) for k in cfg["sleeves"]}
        amount = amount or cfg["monthly_amount"]
        money = allocate.split(values, config.targets(cfg), amount, cfg["min_purchase"], cfg["round_to"])
        buys = [dict(sleeve=k, amount=money[k], **self.fund_for(k, held)) for k in cfg["sleeves"] if k in money]
        out = dict(month=month, priced_on=self.priced_on.isoformat(), amount=amount, buys=buys, values=values,
                   holdings=held, drift=allocate.drift(values, cfg),
                   recorded=any(r["plan_month"] == month for r in self.book.rows()), score=None)
        flows = self.book.flows()
        if flows:
            worth = sum(values.values())
            index = returns.same_money_in(flows, amfi.history(cfg["benchmark_code"]))
            out["score"] = dict(invested=-sum(a for _, a in flows), worth=worth, index_worth=index,
                                xirr=returns.xirr(flows, worth, self.priced_on),
                                index_xirr=returns.xirr(flows, index, self.priced_on))
        self.folder.mkdir(parents=True, exist_ok=True)
        keep = {k: out[k] for k in ("month", "amount", "buys")}
        if not out["recorded"]:
            (self.folder / f"plan-{month}.json").write_text(json.dumps(keep, indent=1, ensure_ascii=False))
        return out

    def confirm(self, month: str, on: date) -> list[dict]:
        """Record a month's plan as bought. All of it, or none of it."""
        f = self.folder / f"plan-{month}.json"
        if not f.exists():
            raise DataError(f"There is no saved plan for {month}.")
        rows = [self._row(b["sleeve"], b["code"], b["name"], "buy", b["amount"], on) for b in json.loads(f.read_text())["buys"]]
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

    # --- once a year ---
    def review(self) -> list[dict]:
        out = []
        for h in self.holdings():
            s = self.cfg["sleeves"][h["sleeve"]]
            live = [f for f in self._universe(s) if abs((f["nav"] or 0) / h["price"] - 1) < 0.001
                    and amfi._norm(f["name"]) == amfi._norm(h["name"])]
            if not live:
                out.append(dict(h, reason="could not be found in AMFI's performance data, so it was not reviewed", best=None))
                continue
            best = self._best(s)
            reason = None if best["code"] == h["code"] else select.review_fund(live[0], best, s, self.cfg["review"])
            row = dict(h, reason=reason, best=best if reason else None)
            if reason:
                row["sell"] = self._sell_case(h, live[0], best, s)
            out.append(row)
        return out

    def _sell_case(self, h: dict, mine: dict, best: dict, sleeve: dict) -> dict:
        c = tax.on_sale(self.book.lots(h["code"]), h["price"], sleeve["asset"], self.today, self.cfg)
        bill, payback = c["tax"] + c["exit_load"], None
        if sleeve["rule"] == "tracking" and None not in (select.shortfall(mine), select.shortfall(best)):
            yearly = h["value"] * (select.shortfall(mine) - select.shortfall(best)) / 100
            payback = bill / yearly if yearly > 0 else None
        ok = payback is not None and payback <= self.cfg["review"]["max_payback_years"]
        return dict(c, payback_years=payback, worth_selling=ok)
