"""Offline CAMS / KFintech CAS PDF importer, Regular-plan detector, and registrar unit reconciler."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from . import amfi
from .errors import DataError


def read_cas_pdf(pdf_path: str | Path, password: str) -> dict:
    """Parse a password-protected CAMS/KFintech CAS PDF locally without network access."""
    try:
        import casparser
    except ImportError as e:
        raise DataError("Install casparser (pip install casparser) to import CAMS/KFintech CAS PDFs.") from e
    p = Path(pdf_path)
    if not p.exists():
        raise DataError(f"CAS file not found: {p}")
    try:
        return casparser.read_cas_pdf(str(p), password, output="dict")
    except Exception as e:
        raise DataError(f"Could not read CAS PDF ({type(e).__name__}): {e}") from e


def _parse_date(val) -> date | None:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y"):
            try:
                return datetime.strptime(val.strip(), fmt).date()
            except ValueError:
                continue
    return None


def _guess_sleeve(scheme_name: str, cfg: dict) -> str | None:
    low = scheme_name.lower()
    sleeves = cfg["sleeves"]
    rules = [
        ("arbitrage", ("arbitrage",)),
        ("gold", ("gold",)),
        ("smallcap", ("small cap", "smallcap")),
        ("midcap", ("midcap 150", "mid cap", "midcap")),
        ("next50", ("next 50",)),
        ("nifty50", ("nifty 50", "nifty50")),
        ("debt", ("corporate bond", "short duration", "money market", "liquid")),
    ]
    for key, tokens in rules:
        if key in sleeves and any(tok in low for tok in tokens):
            return key
    return None


def _match_amfi_code(scheme: dict, prices: dict[int, dict]) -> int | None:
    isin = str(scheme.get("isin") or "").strip()
    if isin:
        hit = amfi.find_by_isin(prices, isin)
        if hit is not None:
            return hit
    norm = amfi._norm(str(scheme.get("scheme") or ""))
    hits = [c for c, r in prices.items() if amfi.is_direct_growth(r) and amfi._norm(r["name"]) == norm]
    return hits[0] if len(hits) == 1 else None


def inspect_cas(
    pdf_path: str | Path,
    password: str,
    prices: dict[int, dict],
    cfg: dict,
    existing_rows: list[dict],
    choices: dict[str, int] | None = None,
) -> dict:
    """Audit a CAS PDF offline: detect Regular plans, map Direct Growth lots, and reconcile units."""
    data = read_cas_pdf(pdf_path, password)
    choices = choices or {}
    code_to_sleeve = {code: sl for sl, code in choices.items()}
    for r in existing_rows:
        code_to_sleeve[r["code"]] = r["sleeve"]

    seen_keys = {
        (r["date"], r["code"], r["type"], round(float(r["units"]), 3))
        for r in existing_rows
    }
    ledger_units: dict[int, float] = {}
    for r in existing_rows:
        sign = 1.0 if r["type"] == "buy" else -1.0
        ledger_units[r["code"]] = ledger_units.get(r["code"], 0.0) + sign * float(r["units"])

    new_rows: list[dict] = []
    regular_warnings: list[dict] = []
    unmatched: list[dict] = []
    reconciliation: list[dict] = []

    for folio in data.get("folios") or []:
        for scheme in folio.get("schemes") or []:
            sname = str(scheme.get("scheme") or "").strip()
            isin = str(scheme.get("isin") or "").strip()
            advisor = str(scheme.get("advisor") or "").strip().upper()
            val_obj = scheme.get("valuation") or {}
            cas_units = float(scheme.get("close") or val_obj.get("units") or 0.0)
            cas_val = float(val_obj.get("value") or 0.0)

            is_regular = "regular" in sname.lower() or (advisor not in ("", "DIRECT") and "direct" not in sname.lower())
            if is_regular:
                if cas_units > 0.001 or cas_val > 1.0:
                    regular_warnings.append(dict(scheme=sname, isin=isin, units=round(cas_units, 4), value=round(cas_val, 2)))
                continue

            code = _match_amfi_code(scheme, prices)
            if code is None:
                if cas_units > 0.001:
                    unmatched.append(dict(scheme=sname, isin=isin, reason="not matched to a Direct Growth AMFI code"))
                continue

            sleeve = code_to_sleeve.get(code) or _guess_sleeve(prices[code]["name"], cfg)
            if sleeve is None or sleeve not in cfg["sleeves"]:
                if cas_units > 0.001:
                    unmatched.append(dict(scheme=prices[code]["name"], isin=isin, code=code, reason="does not map to a configured sleeve"))
                continue

            added_net = 0.0
            for tx in scheme.get("transactions") or []:
                tx_date = _parse_date(tx.get("date"))
                raw_units = tx.get("units")
                raw_amt = tx.get("amount")
                if tx_date is None or raw_units is None or raw_amt is None:
                    continue
                try:
                    u, a = float(raw_units), float(raw_amt)
                except (TypeError, ValueError):
                    continue
                if abs(u) <= 1e-6 or abs(a) <= 1e-6:
                    continue
                kind = "buy" if u > 0 else "sell"
                key = (tx_date, code, kind, round(abs(u), 3))
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                new_rows.append(
                    dict(
                        date=tx_date,
                        sleeve=sleeve,
                        code=code,
                        name=prices[code]["name"],
                        type=kind,
                        amount=abs(a),
                        units=abs(u),
                    )
                )
                added_net += u

            expected_units = ledger_units.get(code, 0.0) + added_net
            diff = cas_units - expected_units
            reconciliation.append(
                dict(
                    sleeve=sleeve,
                    code=code,
                    name=prices[code]["name"],
                    cas_units=round(cas_units, 4),
                    ledger_units=round(expected_units, 4),
                    diff_units=round(diff, 4),
                    ok=abs(diff) <= 0.01,
                )
            )

    new_rows.sort(key=lambda r: r["date"])
    return dict(
        period=data.get("statement_period") or {},
        new_rows=new_rows,
        regular_warnings=regular_warnings,
        unmatched=unmatched,
        reconciliation=reconciliation,
    )
