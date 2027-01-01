"""Free public data: AMFI (prices, size, returns, cost) and mfapi.in (price history). No login needed."""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from functools import lru_cache

import requests

from .config import ROOT
from .errors import DataError

NAVALL = "https://portal.amfiindia.com/spages/NAVAll.txt"
PERF = "https://www.amfiindia.com/gateway/pollingsebi/api/amfi/fundperformance"
TER = "https://www.amfiindia.com/api/populate-te-rdata-revised"
RECENT = "https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx"
HISTORY = "https://api.mfapi.in/mf/{}"

CACHE = ROOT / ".cache"

_http = requests.Session()
_http.headers["User-Agent"] = "Mozilla/5.0 (personal portfolio tool)"


def _call(method: str, url: str, **kw) -> requests.Response:
    for attempt in range(4):
        try:
            r = _http.request(method, url, timeout=60, **kw)
            if r.status_code == 200:
                return r
            problem = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            problem = type(e).__name__
        time.sleep(2 ** attempt)
    raise DataError(f"{url.split('/')[2]} did not answer ({problem}). Nothing was calculated; try again later.")


# --- today's prices ---------------------------------------------------------------
def parse_navall(text: str) -> dict[int, dict]:
    rows = {}
    for line in text.splitlines():
        p = [x.strip() for x in line.split(";")]
        if len(p) != 8 or not p[0].isdigit():
            continue
        try:
            nav, d = float(p[6]), datetime.strptime(p[7], "%d-%b-%Y").date()
        except ValueError:
            continue
        if nav > 0:
            rows[int(p[0])] = dict(name=p[3], plan=p[4], option=p[5], nav=nav, date=d)
    if not rows:
        raise DataError("AMFI's price file is empty or its format has changed.")
    return rows


@lru_cache(None)
def prices() -> dict[int, dict]:
    return parse_navall(_call("GET", NAVALL).text)


def latest_date(rows: dict[int, dict]) -> date:
    """The day most funds were last priced (liquid funds also publish on weekends)."""
    days = [r["date"] for r in rows.values()]
    recent = max(days)
    counts = {d: days.count(d) for d in {x for x in days if (recent - x).days <= 7}}
    return max(counts, key=counts.get)


def check_fresh(priced: date, today: date, max_age: int) -> None:
    if (today - priced).days > max_age:
        raise DataError(f"Latest prices are from {priced:%d %b %Y}, which is too old. Nothing was calculated.")


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def find_code(rows: dict[int, dict], name: str, nav: float) -> int:
    """Scheme code of the direct growth plan. The price must match too, so a similar name cannot slip in."""
    hits = [c for c, r in rows.items()
            if _norm(r["name"]) == _norm(name) and "direct" in r["plan"].lower()
            and not re.search("idcw|dividend|income dist|payout|bonus", r["option"], re.I)]
    hits = [c for c in hits if abs(rows[c]["nav"] / nav - 1) < 0.001]
    if len(hits) != 1:
        raise DataError(f"Could not match '{name}' to exactly one direct growth plan in AMFI's price file.")
    return hits[0]


# --- size and returns against benchmark ---------------------------------------------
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
            return [dict(name=x["schemeName"].strip(), benchmark=x["benchmark"] or "", size_cr=x["dailyAUM"], nav=x["navDirect"],
                         r={y: x[f"return{y}YearDirect"] for y in (1, 3, 5, 10)},
                         b={y: x[f"return{y}YearBenchmark"] for y in (1, 3, 5, 10)}) for x in data]
    raise DataError("AMFI returned no fund performance data for the last week.")


# --- cost ------------------------------------------------------------------------------
@lru_cache(None)
def _ter_page(month: str, page: int) -> dict:
    """One page of a finished month. Those never change, so they are kept in .cache/."""
    saved = CACHE / f"ter-{month}-{page}.json"
    if saved.exists():
        return json.loads(saved.read_text(encoding="utf-8"))
    q = {"MF_ID": "All", "Month": month, "strCat": "-1", "strType": "-1", "page": page, "pageSize": 100}
    try:
        body = _call("GET", TER, params=q).json()
    except ValueError as e:
        raise DataError("AMFI's cost list returned something unreadable. Try again later.") from e
    if not body.get("data"):
        raise DataError(f"AMFI has no cost data for {month}.")
    CACHE.mkdir(exist_ok=True)
    saved.write_text(json.dumps(body), encoding="utf-8")
    return body


@lru_cache(None)
def _ter_month(on: date) -> str:
    """Latest month that is fully published: the one before `on`'s month."""
    last = on.replace(day=1) - timedelta(days=1)
    return f"{last:%m-%Y}"


def _sort_key(name: str) -> str:
    return name.strip().lower()


@lru_cache(None)
def cost(name: str, on: date) -> float | None:
    """Direct-plan expense ratio in %. The list is sorted by fund name, so search it rather than download it all."""
    month, want = _ter_month(on), _sort_key(name)
    lo, hi = 1, _ter_page(month, 1)["meta"]["pageCount"]
    while lo <= hi:
        mid = (lo + hi) // 2
        rows = _ter_page(month, mid)["data"]
        hits = [r for r in rows if _norm(r["Scheme_Name"]) == _norm(name)]
        if hits:
            return float(max(hits, key=lambda r: r["TER_Date"])["D_TER"])
        if want < _sort_key(rows[0]["Scheme_Name"]):
            hi = mid - 1
        elif want > _sort_key(rows[-1]["Scheme_Name"]):
            lo = mid + 1
        else:
            return None
    return None


def costs(names: list[str], on: date) -> dict[str, float | None]:
    with ThreadPoolExecutor(5) as pool:
        return dict(zip(names, pool.map(lambda n: cost(n, on), names)))


# --- price history ---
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
    data = _call("GET", HISTORY.format(code)).json().get("data") or []
    known = {datetime.strptime(x["date"], "%d-%m-%Y").date(): float(x["nav"]) for x in data if float(x["nav"]) > 0}
    if not known:
        raise DataError(f"No price history for scheme {code}.")
    last, until = max(known), latest_date(prices())
    if last < until:
        if (until - last).days > 90:
            raise DataError(f"Price history for scheme {code} stops at {last:%d %b %Y}.")
        known.update(recent(last, until).get(code, []))
    return sorted(known.items())
