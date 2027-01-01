import csv
from datetime import date

import pytest

from mfpm import allocate, amfi, config, ledger, returns, select, tax
from mfpm.errors import DataError


@pytest.fixture
def cfg():
    return config.load()


# --- config -----------------------------------------------------------------
def test_targets_must_add_to_100(cfg):
    cfg["sleeves"]["gold"]["target_pct"] = 11
    with pytest.raises(DataError, match="add up to 101"):
        config.validate(cfg)


# --- splitting the month's money ---------------------------------------------
T = {"a": 50, "b": 30, "c": 20}


def test_first_month_matches_targets():
    assert allocate.split({}, T, 10000, 500, 100) == {"a": 5000, "b": 3000, "c": 2000}


def test_new_money_goes_to_what_is_below_target():
    got = allocate.split({"a": 90000, "b": 30000, "c": 10000}, T, 10000, 500, 100)
    assert got == {"c": 10000} or got.get("a", 0) == 0
    assert sum(got.values()) == 10000


@pytest.mark.parametrize("amount", [500, 999, 20000, 22222, 25000])
@pytest.mark.parametrize("held", [{}, {"a": 1}, {"a": 51000, "b": 29500, "c": 19900}, {"a": 1e7}])
def test_amounts_always_add_up_and_respect_minimum(held, amount):
    got = allocate.split(held, T, amount, 500, 100)
    assert sum(got.values()) == amount
    assert all(v >= 500 for v in got.values())


def test_amount_below_minimum_is_refused():
    with pytest.raises(DataError):
        allocate.split({}, T, 400, 500, 100)


def test_drift_reports_only_outside_band(cfg):
    ok = {"nifty50": 35, "next50": 10, "midcap": 25, "smallcap": 10, "gold": 14, "debt": 6}
    assert allocate.drift(ok, cfg) == []
    off = dict(ok, gold=40)
    hits = {d["asset"]: d for d in allocate.drift(off, cfg)}
    assert hits["gold"]["actual_pct"] > hits["gold"]["target_pct"]


# --- choosing funds -----------------------------------------------------------
def fund(name, size=5000, **kw):
    base = dict(name=name, benchmark="NIFTY 50 TRI", size_cr=size, nav=10.0,
                r={3: 10.0, 5: 12.0, 10: 13.0}, b={3: 10.2, 5: 12.2, 10: 12.0})
    base.update(kw)
    return base


SL = dict(rule="tracking", benchmark="NIFTY 50 TRI", exclude=["ELSS", "ETF"], min_size_cr=1000)


def test_tracking_picks_smallest_shortfall_not_excluded_or_tiny():
    fs = [fund("Good", r={3: 10.1, 5: 12.1, 10: 13}), fund("Worse"),
          fund("Tiny", size=10, r={3: 10.2, 5: 12.2, 10: 13}),
          fund("X ELSS", r={3: 10.2, 5: 12.2, 10: 13}),
          fund("Other", benchmark="NIFTY 500 TRI", r={3: 20, 5: 20, 10: 20}),
          fund("New", r={3: 10.2, 5: None, 10: None})]
    assert [f["name"] for f in select.eligible(fs, SL)] == ["Good", "Worse"]


def test_cheapest_ignores_performance_once_eligible():
    sl = dict(rule="cheapest", min_size_cr=1000, max_size_cr=50000, must_beat_benchmark_years=[5, 10])
    star = fund("Star", r={3: 40, 5: 40, 10: 40})
    plain = fund("Plain", r={3: 10, 5: 12.3, 10: 12.1})
    lag = fund("Lag", r={3: 10, 5: 11, 10: 12.1})
    el = select.eligible([star, plain, lag], sl)
    assert {f["name"] for f in el} == {"Star", "Plain"}
    assert select.choose(el, sl, lambda ns: {"Star": 0.9, "Plain": 0.4})["name"] == "Plain"


def test_cheapest_refuses_to_guess_a_missing_cost():
    sl = dict(rule="cheapest", min_size_cr=1000, must_beat_benchmark_years=[])
    with pytest.raises(DataError, match="cost"):
        select.choose([fund("A")], sl, lambda ns: {n: None for n in ns})


def test_no_eligible_fund_is_an_error():
    with pytest.raises(DataError):
        select.choose([], SL, lambda ns: {})


def test_review_flags(cfg):
    rv = cfg["review"]
    best = fund("Best", r={3: 10.1, 5: 12.1, 10: 13})
    assert select.review_fund(fund("Held"), best, SL, rv) is None           # 0.1 behind: keep
    lag = fund("Held", r={3: 9.5, 5: 11.5, 10: 12})
    assert "behind" in select.review_fund(lag, best, SL, rv)
    act = dict(rule="cheapest", asset="equity", min_size_cr=1000, must_beat_benchmark_years=[5, 10])
    assert select.review_fund(fund("H", r={3: 9, 5: 13, 10: 13}), best, act, rv) is None
    assert select.review_fund(fund("H", r={3: 9, 5: 11, 10: 13}), best, act, rv)


# --- parsing --------------------------------------------------------------------
NAVALL = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date

Open Ended Schemes(Other Scheme - Index Funds)

UTI Mutual Fund

120716;INF1;-;UTI Nifty 50 Index Fund;Direct Plan;Growth;178.28;31-Dec-2026
120717;INF2;-;UTI Nifty 50 Index Fund;Direct Plan;IDCW Option;90.1;31-Dec-2026
120718;INF3;-;UTI Nifty 50 Index Fund;Regular Plan;Growth;170.1;31-Dec-2026
120620;INF4;-;ICICI Prudential Nifty 50 Index Fund;Direct Plan;Cumulative;267.9;31-Dec-2026
1;INF5;-;Broken Fund;Direct Plan;Growth;N.A.;31-Dec-2026
"""


def test_navall_keeps_only_priced_rows_and_matches_direct_growth():
    rows = amfi.parse_navall(NAVALL)
    assert 1 not in rows and rows[120716]["nav"] == 178.28
    assert amfi.find_code(rows, "UTI Nifty 50 Index Fund", 178.28) == 120716
    assert amfi.find_code(rows, "ICICI PRUDENTIAL Nifty 50  Index Fund", 267.9) == 120620


def test_name_match_with_different_price_is_refused():
    rows = amfi.parse_navall(NAVALL)
    with pytest.raises(DataError):
        amfi.find_code(rows, "UTI Nifty 50 Index Fund", 999.0)


def test_empty_or_changed_navall_is_an_error():
    with pytest.raises(DataError):
        amfi.parse_navall("<html>maintenance</html>")


def test_history_gap_is_filled_from_amfi(monkeypatch):
    class R:
        def __init__(self, **kw): self.__dict__.update(kw)
        def json(self): return self.body
    old = R(body=dict(data=[dict(date="24-12-2026", nav="10"), dict(date="23-12-2026", nav="9")]))
    new = R(text="5;Fund;Direct Plan;Growth;X;;12;31-Dec-2026\n5;Fund;Direct Plan;Growth;X;;11;28-Dec-2026\n")
    monkeypatch.setattr(amfi, "_call", lambda m, url, **kw: old if "mfapi" in url else new)
    monkeypatch.setattr(amfi, "prices", lambda: {5: dict(date=date(2026, 12, 31))})
    amfi.history.cache_clear(); amfi.recent.cache_clear()
    got = amfi.history(5)
    amfi.history.cache_clear(); amfi.recent.cache_clear()
    assert [n for _, n in got] == [9, 10, 11, 12]


def test_stale_prices_refused():
    amfi.check_fresh(date(2026, 12, 31), date(2027, 1, 4), 6)
    with pytest.raises(DataError, match="old"):
        amfi.check_fresh(date(2026, 12, 20), date(2027, 1, 4), 6)


# --- ledger -----------------------------------------------------------------------
def test_ledger_roundtrip_and_duplicate_month(tmp_path):
    L = ledger.Ledger(tmp_path)
    assert L.rows() == []
    rows = [dict(date=date(2027, 1, 5), sleeve="gold", code=1, name="G", type="buy", amount=2500.0, units=100.0)]
    L.add(rows, plan_month="2027-01")
    assert L.units() == {1: 100.0}
    with pytest.raises(DataError, match="already recorded"):
        L.add(rows, plan_month="2027-01")
    assert len(L.rows()) == 1


def test_cannot_sell_more_than_held(tmp_path):
    L = ledger.Ledger(tmp_path)
    L.add([dict(date=date(2027, 1, 5), sleeve="gold", code=1, name="G", type="buy", amount=100.0, units=10.0)])
    with pytest.raises(DataError, match="more units"):
        L.add([dict(date=date(2027, 2, 5), sleeve="gold", code=1, name="G", type="sell", amount=200.0, units=11.0)])


def test_lots_are_sold_oldest_first(tmp_path):
    L = ledger.Ledger(tmp_path)
    r = lambda d, t, a, u: dict(date=d, sleeve="gold", code=1, name="G", type=t, amount=a, units=u)
    L.add([r(date(2025, 1, 1), "buy", 100, 10), r(date(2026, 1, 1), "buy", 200, 10), r(date(2026, 6, 1), "sell", 300, 15)])
    (lot,) = L.lots(1)
    assert lot["units"] == pytest.approx(5) and lot["date"] == date(2026, 1, 1) and lot["cost"] == pytest.approx(100)


def test_bad_ledger_row_names_the_line(tmp_path):
    L = ledger.Ledger(tmp_path)
    L.add([dict(date=date(2027, 1, 5), sleeve="gold", code=1, name="G", type="buy", amount=100.0, units=10.0)])
    with open(L.path, "a", newline="") as f:
        csv.writer(f).writerow(["05/01/2027", "gold", 1, "G", "buy", "x", 1, ""])
    with pytest.raises(DataError, match="line 3"):
        L.rows()


def test_units_from_amount_use_first_price_on_or_after(tmp_path):
    hist = [(date(2027, 1, 4), 10.0), (date(2027, 1, 6), 20.0)]
    nav, units = ledger.units_for(2000, date(2027, 1, 5), hist)
    assert nav == 20.0 and units == pytest.approx(2000 * (1 - 0.00005) / 20)
    with pytest.raises(DataError):
        ledger.units_for(2000, date(2027, 1, 7), hist)


# --- tax -----------------------------------------------------------------------------
def lot(d, units, cost):
    return dict(date=d, units=units, cost=cost)


def test_equity_tax(cfg):
    on = date(2028, 6, 1)
    long = [lot(date(2026, 1, 1), 100, 100000)]
    assert tax.on_sale(long, 3250.0, "equity", on, cfg)["tax"] == pytest.approx(100000 * .125 * 1.04)
    assert tax.on_sale(long, 2000.0, "equity", on, cfg)["tax"] == 0         # inside the exemption
    short = [lot(date(2028, 1, 1), 100, 100000)]
    r = tax.on_sale(short, 1100.0, "equity", on, cfg)
    assert r["tax"] == pytest.approx(10000 * .2 * 1.04) and r["exit_load"] == pytest.approx(1100)


def test_exactly_twelve_months_is_still_short_term(cfg):
    r = tax.on_sale([lot(date(2027, 6, 1), 100, 100000)], 1100.0, "equity", date(2028, 6, 1), cfg)
    assert r["tax"] > 0


def test_debt_is_slab_and_loss_is_not_negative_tax(cfg):
    on = date(2030, 1, 1)
    assert tax.on_sale([lot(date(2027, 1, 1), 1, 1000)], 1100.0, "debt", on, cfg)["tax"] == pytest.approx(100 * .3 * 1.04)
    assert tax.on_sale([lot(date(2027, 1, 1), 1, 1000)], 900.0, "debt", on, cfg)["tax"] == 0


# --- returns ---------------------------------------------------------------------------
def test_xirr():
    assert returns.xirr([(date(2025, 1, 1), -100)], 110, date(2026, 1, 1)) == pytest.approx(.10, abs=1e-4)
    assert returns.xirr([(date(2025, 1, 1), -100)], 50, date(2026, 1, 1)) == pytest.approx(-.5, abs=1e-4)
    assert returns.xirr([(date(2026, 12, 20), -100)], 101, date(2027, 1, 1)) is None   # too short to annualise
    assert returns.xirr([], 0, date(2027, 1, 1)) is None


def test_benchmark_uses_same_cash_flows():
    hist = [(date(2026, 1, 1), 10.0), (date(2026, 2, 2), 20.0), (date(2026, 3, 1), 40.0)]
    flows = [(date(2026, 1, 1), -100.0), (date(2026, 2, 1), -100.0)]
    assert returns.same_money_in(flows, hist) == pytest.approx((10 + 5) * 40, rel=1e-3)
