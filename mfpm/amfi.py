"""Free public data: AMFI (prices, size, returns, IR, cost), TER fallback CSV, and mfapi.in (price history)."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from threading import get_ident

import requests

from .config import ROOT
from .errors import DataError

NAVALL = "https://portal.amfiindia.com/spages/NAVAll.txt"
PERF = "https://www.amfiindia.com/gateway/pollingsebi/api/amfi/fundperformance"
TER = "https://www.amfiindia.com/api/populate-te-rdata-revised"
TER_FALLBACK = "https://raw.githubusercontent.com/captn3m0/india-mutual-fund-ter-tracker/main/data.csv"
RECENT = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
HISTORY = "https://api.mfapi.in/mf/{}"

CACHE = ROOT / ".cache"

_http = requests.Session()
_http.headers["User-Agent"] = "Mozilla/5.0 (personal portfolio tool)"

_NON_GROWTH_RE = re.compile(r"idcw|dividend|income dist|payout|bonus", re.I)
_NAVALL_SECTION_RE = re.compile(r"^(Open Ended|Close Ended|Interval Fund|Scheme Code)", re.I)


def _save(file: Path, text: str) -> None:
    """Lookups run in parallel, so a cache file must appear complete or not at all."""
    CACHE.mkdir(exist_ok=True)
    tmp = file.with_name(f"{file.name}.{os.getpid()}-{get_ident()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(file)


def _call(method: str, url: str, retries: int = 4, timeout: int = 60, **kw) -> requests.Response:
    problem = "unknown error"
    for attempt in range(retries):
        try:
            r = _http.request(method, url, timeout=timeout, **kw)
            if r.status_code == 200:
                return r
            problem = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            problem = type(e).__name__
        if attempt + 1 < retries:
            time.sleep(2 ** attempt)
    raise DataError(f"{url.split('/')[2]} did not answer ({problem}). Nothing was calculated; try again later.")


_DEFAULT_CALL = _call


# --- today's prices ---------------------------------------------------------------
def is_direct_growth(row: dict) -> bool:
    """True only for Direct Plan Growth / Cumulative options (excludes IDCW, dividend, payout, bonus)."""
    return "direct" in row.get("plan", "").lower() and not _NON_GROWTH_RE.search(row.get("option", ""))


def parse_navall(text: str) -> dict[int, dict]:
    rows: dict[int, dict] = {}
    current_amc = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if ";" not in line:
            if not _NAVALL_SECTION_RE.match(line):
                current_amc = line
            continue
        p = [x.strip() for x in line.split(";")]
        if len(p) != 8 or not p[0].isdigit():
            continue
        try:
            nav, d = float(p[6]), datetime.strptime(p[7], "%d-%b-%Y").date()
        except ValueError:
            continue
        if nav > 0:
            isin = p[1] if p[1] and p[1] != "-" else ""
            rows[int(p[0])] = dict(
                name=p[3], plan=p[4], option=p[5], nav=nav, date=d, isin=isin, amc=current_amc
            )
    if not rows:
        raise DataError("AMFI's price file is empty or its format has changed.")
    return rows


@lru_cache(None)
def prices() -> dict[int, dict]:
    return parse_navall(_call("GET", NAVALL).text)


def latest_date(rows: dict[int, dict]) -> date:
    """The day most funds were last priced (liquid funds also publish on weekends)."""
    days = [r["date"] for r in rows.values()]
    recent_day = max(days)
    counts = {d: days.count(d) for d in {x for x in days if (recent_day - x).days <= 7}}
    return max(counts, key=counts.get)


def check_fresh(priced: date, today: date, max_age: int) -> None:
    if (today - priced).days > max_age:
        raise DataError(f"Latest prices are from {priced:%d %b %Y}, which is too old. Nothing was calculated.")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def amc_of(row_or_name: dict | str) -> str:
    """Official AMC name from NAVAll.txt when available, else a stable name prefix."""
    if isinstance(row_or_name, dict):
        if row_or_name.get("amc"):
            return row_or_name["amc"].strip()
        name = row_or_name.get("name", "")
    else:
        name = row_or_name
    parts = name.strip().split()
    return " ".join(parts[:2]) if len(parts) >= 2 else name.strip()


def find_code(rows: dict[int, dict], name: str, nav: float) -> int:
    """Scheme code of the direct growth plan. The price must match too, so a similar name cannot slip in."""
    hits = [c for c, r in rows.items() if _norm(r["name"]) == _norm(name) and is_direct_growth(r)]
    hits = [c for c in hits if abs(rows[c]["nav"] / nav - 1) < 0.001]
    if len(hits) != 1:
        raise DataError(f"Could not match '{name}' to exactly one direct growth plan in AMFI's price file.")
    return hits[0]


def find_by_isin(rows: dict[int, dict], isin: str) -> int | None:
    """Find Direct Growth AMFI scheme code by exact ISIN (used by CAS PDF importer)."""
    want = isin.strip().upper()
    if not want:
        return None
    hits = [c for c, r in rows.items() if r.get("isin", "").upper() == want and is_direct_growth(r)]
    return hits[0] if len(hits) == 1 else None


# --- size, returns, and official Information Ratios against benchmark ---------------
@lru_cache(None)
def performance(category: int, sub_category: int, on: date) -> list[dict]:
    """Every open-ended fund in an AMFI category. Steps back over days with no report."""
    for back in range(6):
        d = on - timedelta(days=back)
        body = dict(maturityType=1, category=category, subCategory=sub_category, mfid=0, reportDate=f"{d:%d-%b-%Y}")
        try:
            data = _call("POST", PERF, json=body).json().get("data")
        except ValueError:
            data = None
        if data:
            return [
                dict(
                    name=x["schemeName"].strip(),
                    benchmark=x["benchmark"] or "",
                    size_cr=x["dailyAUM"],
                    nav=x["navDirect"],
                    r={y: x[f"return{y}YearDirect"] for y in (1, 3, 5, 10)},
                    b={y: x[f"return{y}YearBenchmark"] for y in (1, 3, 5, 10)},
                    ir={y: x.get(f"ir{y}YrDirect") for y in (1, 3, 5, 10)},
                )
                for x in data
            ]
    raise DataError("AMFI returned no fund performance data for the last week.")


# --- cost (AMFI primary + captn3m0 BER/TER tracker CSV fallback) --------------------
@lru_cache(None)
def _ter_page(month: str, page: int) -> dict:
    """One page of a finished month. Those never change, so they are kept in .cache/."""
    saved = CACHE / f"ter-{month}-{page}.json"
    if saved.exists():
        return json.loads(saved.read_text(encoding="utf-8"))
    q = {"MF_ID": "All", "Month": month, "strCat": "-1", "strType": "-1", "page": page, "pageSize": 100}
    try:
        body = _call("GET", TER, params=q, retries=2, timeout=15).json()
    except ValueError as e:
        raise DataError("AMFI's cost list returned something unreadable. Try again later.") from e
    if not body.get("data"):
        raise DataError(f"AMFI has no cost data for {month}.")
    _save(saved, json.dumps(body))
    return body


@lru_cache(None)
def _ter_month(on: date) -> str:
    """Latest month that is fully published: the one before `on`'s month."""
    last = on.replace(day=1) - timedelta(days=1)
    return f"{last:%m-%Y}"


def parse_ter_fallback_csv(text: str, kind: str = "ter") -> dict[str, float]:
    """Parse captn3m0/india-mutual-fund-ter-tracker CSV into {normalized_name: direct_ter_or_ber_pct}."""
    out: dict[str, float] = {}
    reader = csv.DictReader(io.StringIO(text))
    for row in reader:
        name = (row.get("Scheme Name") or "").strip()
        if kind == "ber":
            raw = row.get("Direct Plan - Base Expense Ratio (BER) (%)") or row.get("Direct Plan - Total TER (%)")
        else:
            raw = row.get("Direct Plan - Total TER (%)") or row.get("Direct Plan - Base Expense Ratio (BER) (%)")
        if not name or raw is None or raw == "":
            continue
        try:
            out[_norm(name)] = float(raw)
        except ValueError:
            continue
    return out


@lru_cache(None)
def _ter_fallback(on: date, kind: str = "ter") -> dict[str, float]:
    """Cached fallback TER/BER map from open SEBI/AMFI tracker CSV."""
    saved = CACHE / f"ter-fallback-{on:%Y-%m}.csv"
    if saved.exists():
        return parse_ter_fallback_csv(saved.read_text(encoding="utf-8"), kind=kind)
    text = _call("GET", TER_FALLBACK, retries=1, timeout=15).text
    parsed = parse_ter_fallback_csv(text, kind=kind)
    if not parsed:
        raise DataError("Fallback TER CSV is empty or its format has changed.")
    _save(saved, text)
    return parsed


def _sort_key(name: str) -> str:
    return name.strip().lower()


def _amfi_cost_search(name: str, on: date, kind: str = "ter") -> float | None:
    month, want = _ter_month(on), _sort_key(name)
    lo, hi = 1, _ter_page(month, 1)["meta"]["pageCount"]
    while lo <= hi:
        mid = (lo + hi) // 2
        rows = _ter_page(month, mid)["data"]
        hits = [r for r in rows if _norm(r["Scheme_Name"]) == _norm(name)]
        if hits:
            latest = max(hits, key=lambda r: r["TER_Date"])
            raw = (latest.get("D_BER") or latest.get("D_TER")) if kind == "ber" else latest["D_TER"]
            return float(raw)
        if want < _sort_key(rows[0]["Scheme_Name"]):
            hi = mid - 1
        elif want > _sort_key(rows[-1]["Scheme_Name"]):
            lo = mid + 1
        else:
            return None
    return None


@lru_cache(None)
def cost(name: str, on: date, kind: str = "ter") -> float | None:
    """Direct-plan expense ratio in % (`kind='ter'` all-in TER, or `'ber'` SEBI Base Expense Ratio)."""
    amfi_err: DataError | None = None
    try:
        hit = _amfi_cost_search(name, on, kind=kind)
        if hit is not None:
            return hit
    except DataError as e:
        amfi_err = e
    try:
        fallback = _ter_fallback(on, kind=kind).get(_norm(name))
        if fallback is not None:
            return fallback
    except DataError:
        if amfi_err is not None:
            raise amfi_err
    return None


def costs(names: list[str], on: date, kind: str = "ter") -> dict[str, float | None]:
    with ThreadPoolExecutor(5) as pool:
        return dict(zip(names, pool.map(lambda n: cost(n, on, kind=kind), names)))


# --- price history ------------------------------------------------------------------
def parse_recent(text: str) -> dict[int, list[tuple[date, float]]]:
    out: dict[int, list[tuple[date, float]]] = {}
    for line in text.splitlines():
        p = [x.strip() for x in line.split(";")]
        if len(p) != 8 or not p[0].isdigit():
            continue
        try:
            nav, d = float(p[6]), datetime.strptime(p[7], "%d-%b-%Y").date()
        except ValueError:
            continue
        if nav > 0:
            out.setdefault(int(p[0]), []).append((d, nav))
    return out


@lru_cache(None)
def recent(start: date, end: date) -> dict[int, list[tuple[date, float]]]:
    """Official prices of every fund between two dates. AMFI allows at most 90 days at a time."""
    return parse_recent(_call("GET", RECENT, params=dict(frmdt=f"{start:%d-%b-%Y}", todt=f"{end:%d-%b-%Y}")).text)


@lru_cache(None)
def history(code: int) -> list[tuple[date, float]]:
    """All prices, oldest first. mfapi.in can run days behind, so AMFI fills in the latest ones."""
    until = latest_date(prices())
    use_disk_cache = _call is _DEFAULT_CALL
    cache_file = CACHE / f"history-{code}.json"
    if use_disk_cache and cache_file.exists():
        try:
            blob = json.loads(cache_file.read_text(encoding="utf-8"))
            if date.fromisoformat(blob["until"]) >= until and blob.get("data"):
                return [(date.fromisoformat(d), float(n)) for d, n in blob["data"]]
        except (ValueError, KeyError):
            pass

    data = _call("GET", HISTORY.format(code)).json().get("data") or []
    known = {datetime.strptime(x["date"], "%d-%m-%Y").date(): float(x["nav"]) for x in data if float(x["nav"]) > 0}
    if not known:
        raise DataError(f"No price history for scheme {code}.")
    last = max(known)
    if last < until:
        if (until - last).days > 90:
            raise DataError(f"Price history for scheme {code} stops at {last:%d %b %Y}.")
        known.update(recent(last, until).get(code, []))
    out = sorted(known.items())
    if use_disk_cache:
        _save(cache_file, json.dumps({"until": until.isoformat(), "data": [[d.isoformat(), n] for d, n in out]}))
    return out
