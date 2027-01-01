"""What you own, rebuilt from a plain CSV of purchases and sales.

Lives in private/ (git-ignored) or the folder named by MFPM_PRIVATE. Never commit it to a public repository.
"""

from __future__ import annotations

import csv
import os
from datetime import date, datetime
from pathlib import Path

from .config import ROOT
from .errors import DataError

FIELDS = ["date", "sleeve", "code", "name", "type", "amount", "units", "plan_month"]
STAMP_DUTY = 0.00005   # 0.005% taken from every purchase


def private_dir() -> Path:
    return Path(os.environ.get("MFPM_PRIVATE") or ROOT / "private")


def units_for(amount: float, on: date, history: list[tuple[date, float]]) -> tuple[float, float]:
    """(price, units) for a purchase, at the first price published on or after the date."""
    for d, nav in history:
        if d >= on:
            return nav, amount * (1 - STAMP_DUTY) / nav
    raise DataError(f"No price published yet on or after {on:%d %b %Y}. Try again once it is out.")


class Ledger:
    def __init__(self, folder: str | Path | None = None):
        self.path = Path(folder or private_dir()) / "transactions.csv"

    def rows(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        with open(self.path, newline="", encoding="utf-8") as f:
            for n, r in enumerate(csv.DictReader(f), 2):
                try:
                    row = dict(r, date=datetime.strptime(r["date"], "%Y-%m-%d").date(), code=int(r["code"]),
                               amount=float(r["amount"]), units=float(r["units"]))
                    if row["type"] not in ("buy", "sell") or row["units"] <= 0 or row["amount"] <= 0:
                        raise ValueError("type must be buy or sell, and amount and units above zero")
                except (ValueError, KeyError, TypeError) as e:
                    raise DataError(f"{self.path.name} line {n} cannot be read: {e}") from e
                out.append(row)
        return sorted(out, key=lambda r: r["date"])

    def add(self, new: list[dict], plan_month: str = "") -> None:
        old = self.rows()
        if plan_month and any(r["plan_month"] == plan_month for r in old):
            raise DataError(f"{plan_month} is already recorded. Nothing was added.")
        new = [dict(r, plan_month=plan_month) for r in new]
        for code in {r["code"] for r in new}:
            _lots(sorted(old + new, key=lambda r: r["date"]), code)   # raises if a sale is too big
        self._write(old + new)

    def correct(self, changes: list[tuple[dict, dict]], new: list[dict]) -> None:
        """Replace recorded rows with what the statement says and add missing ones: all of it, or none of it."""
        rows = self.rows()
        for old, fixed in changes:
            rows[rows.index(old)] = fixed
        rows = sorted(rows + [dict(r, plan_month="") for r in new], key=lambda r: r["date"])
        for code in {r["code"] for r in rows}:
            _lots(rows, code)
        self._write(rows)

    def _write(self, rows: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            for r in rows:
                w.writerow(dict(r, date=r["date"].isoformat(), amount=round(r["amount"], 2), units=round(r["units"], 4)))
        tmp.replace(self.path)          # a crash half way leaves the old file intact

    def units(self) -> dict[int, float]:
        rows = self.rows()
        held = {c: sum(x["units"] for x in _lots(rows, c)) for c in {r["code"] for r in rows}}
        return {c: u for c, u in held.items() if u > 0.001}

    def lots(self, code: int) -> list[dict]:
        return _lots(self.rows(), code)

    def info(self) -> dict[int, dict]:
        """Latest name and sleeve recorded for each fund."""
        return {r["code"]: dict(name=r["name"], sleeve=r["sleeve"], last=r["date"]) for r in self.rows()}

    def flows(self) -> list[tuple[date, float]]:
        """Money in is negative, money out is positive."""
        return [(r["date"], -r["amount"] if r["type"] == "buy" else r["amount"]) for r in self.rows()]


def _lots(rows: list[dict], code: int) -> list[dict]:
    lots: list[dict] = []
    for r in rows:
        if r["code"] != code:
            continue
        if r["type"] == "buy":
            lots.append(dict(date=r["date"], units=r["units"], cost=r["amount"]))
            continue
        left = r["units"]
        while left > 0.0005:
            if not lots:
                raise DataError(f"Sale on {r['date']} is for more units of {r['name']} than you held.")
            take = min(left, lots[0]["units"])
            lots[0]["cost"] *= 1 - take / lots[0]["units"]
            lots[0]["units"] -= take
            left -= take
            if lots[0]["units"] <= 0.0005:
                lots.pop(0)
    return lots
