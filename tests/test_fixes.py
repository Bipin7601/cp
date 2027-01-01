"""Problems found when the reviewed version was checked. Each test failed before its fix."""
import json
from datetime import date, timedelta

import pytest

from mfpm import amfi, backtest, cas, config, ledger, report, select
from mfpm.errors import DataError
from mfpm.manager import Manager

DAY = date(2027, 2, 1)
PRICES = {1: dict(name="Navi Nifty 50 Index Fund", plan="Direct Plan", option="Growth", nav=16.0, date=DAY, isin="INF1", amc="Navi")}


@pytest.fixture
def m(monkeypatch, tmp_path):
    monkeypatch.setattr(amfi, "prices", lambda: PRICES)
    m = Manager(config.load(), DAY, tmp_path)
    m.book.add([dict(date=date(2027, 1, 5), sleeve="nifty50", code=1, name="Navi Nifty 50 Index Fund", type="buy",
                     amount=11300.0, units=753.2957)], plan_month="2027-01")
    return m


def statement(monkeypatch, *folios):
    """Each folio is (closing units, [(date, units, amount), ...])."""
    data = dict(folios=[dict(schemes=[dict(scheme="Navi Nifty 50 Index Fund Direct Growth", isin="INF1", advisor="DIRECT", close=close,
                transactions=[dict(date=d, units=u, amount=a) for d, u, a in txs])]) for close, txs in folios])
    monkeypatch.setattr(cas, "read_cas_pdf", lambda p, pw: data)


def test_statement_dated_a_day_later_corrects_the_purchase_instead_of_doubling_it(m, monkeypatch):
    statement(monkeypatch, (748.307, [(date(2027, 1, 6), 748.307, 11299.43)]))
    r = m.import_cas("x", "y", apply=True)
    assert r["new_rows"] == [] and len(r["corrections"]) == 1 and r["applied"]
    (row,) = m.book.rows()
    assert row["units"] == pytest.approx(748.307) and row["date"] == date(2027, 1, 6) and row["plan_month"] == "2027-01"
    again = m.import_cas("x", "y", apply=True)
    assert again["corrections"] == [] and again["new_rows"] == [] and len(m.book.rows()) == 1


def test_import_that_does_not_reconcile_saves_nothing(m, monkeypatch):
    statement(monkeypatch, (900.0, [(date(2027, 1, 20), 50.0, 800.0)]))
    assert m.import_cas("x", "y")["reconciliation"][0]["ok"] is False      # a dry run still shows the problem
    with pytest.raises(DataError, match="does not match"):
        m.import_cas("x", "y", apply=True)
    assert len(m.book.rows()) == 1


def test_two_identical_purchases_on_one_day_are_both_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(amfi, "prices", lambda: PRICES)
    m = Manager(config.load(), DAY, tmp_path)
    tx = (date(2027, 1, 6), 100.0, 1500.0)
    statement(monkeypatch, (200.0, [tx, tx]))
    m.import_cas("x", "y", apply=True)
    assert m.book.units() == {1: 200.0}


def test_same_fund_in_two_folios_reconciles(monkeypatch, tmp_path):
    monkeypatch.setattr(amfi, "prices", lambda: PRICES)
    m = Manager(config.load(), DAY, tmp_path)
    statement(monkeypatch, (100.0, [(date(2027, 1, 6), 100.0, 1500.0)]), (40.0, [(date(2027, 1, 7), 40.0, 600.0)]))
    r = m.import_cas("x", "y", apply=True)
    assert [x["ok"] for x in r["reconciliation"]] == [True] and m.book.units() == {1: 140.0}


def test_plan_saved_under_old_categories_is_refused_before_anything_is_recorded(m):
    (m.folder / "plan-2027-02.json").write_text(json.dumps(dict(month="2027-02", amount=1, buys=[
        dict(sleeve="next50", code=1, name="Old", amount=2500)])))
    with pytest.raises(DataError, match="next50"):
        m.confirm("2027-02", DAY)
    assert len(m.book.rows()) == 1


def test_smallcap_is_chosen_on_cost_and_keeps_its_size_and_patience_checks():
    cfg = config.load()
    s = cfg["sleeves"]["smallcap"]
    assert s["rule"] == "cheapest"
    f = lambda n, size, r: dict(name=n, benchmark="X", size_cr=size, nav=1.0, r={3: r, 5: r}, b={3: 10.0, 5: 10.0})
    star, cheap, giant, lag = f("Star", 9000, 40.0), f("Cheap", 9000, 11.0), f("Giant", 31000, 40.0), f("Lag", 9000, 9.0)
    el = select.eligible([star, cheap, giant, lag], s)
    assert select.choose(el, s, lambda ns: {n: {"Star": 1.0}.get(n, 0.6) for n in ns})["name"] == "Cheap"
    rv = cfg["review"]
    assert select.review_fund_detailed(f("Held", 40000, 12.0), cheap, s, rv)[1] == "structural"
    assert select.review_fund_detailed(lag, cheap, s, rv, held_metrics=dict(beat_pct=60.0)) == (None, None)
    assert select.review_fund_detailed(lag, cheap, s, rv, held_metrics=dict(beat_pct=40.0))[1] == "performance"


def _crash():
    """Flat, then a 30% fall, then flat. Long enough for deposits to hide the fall."""
    return [(date(2022, 1, 1) + timedelta(days=i), 100.0 if i < 400 else 70.0) for i in range(800)]


def test_worst_fall_is_not_hidden_by_monthly_deposits():
    cfg = config.load()
    r = backtest.simulate({k: _crash() for k in cfg["sleeves"]}, _crash(), cfg, date(2022, 1, 5), date(2024, 1, 31))
    assert r["max_dd_pct"] == pytest.approx(30.0, abs=0.1) and r["bench_max_dd_pct"] == pytest.approx(30.0, abs=0.1)


def test_worst_fall_between_two_monthly_dates_is_still_seen():
    cfg = config.load()
    dip = [(d, 60.0 if date(2023, 3, 12) <= d <= date(2023, 3, 20) else 100.0) for d, _ in _crash()]
    r = backtest.simulate({k: dip for k in cfg["sleeves"]}, dip, cfg, date(2022, 1, 5), date(2024, 1, 31))
    assert r["max_dd_pct"] == pytest.approx(40.0, abs=0.1)


def test_benchmark_gets_the_same_tax_harvest_as_the_plan():
    cfg = config.load()
    up = [(date(2021, 1, 1) + timedelta(days=i), 100.0 * 1.0006 ** i) for i in range(2100)]
    for s in cfg["sleeves"].values():       # make every sleeve behave and be taxed exactly like the benchmark
        s.update(asset="equity", tax_class="equity", exit_load_months=12, exit_load_pct=1)
    r = backtest.simulate({k: up for k in cfg["sleeves"]}, up, cfg, date(2021, 1, 5), date(2026, 6, 30))
    assert r["bench_post_tax_worth"] == pytest.approx(r["post_tax_worth"], rel=2e-3)


def test_goal_year_reminder_starts_five_years_before():
    cfg = config.load() | {"goal_year": 2035}
    p = lambda month: dict(month=month, priced_on="", amount=0, buys=[], values={k: 0 for k in cfg["sleeves"]}, drift=[], recorded=False, score=None)
    assert "2035" not in report.monthly(p("2029-12"), cfg) and "2035" in report.monthly(p("2030-01"), cfg)


def test_parallel_lookups_never_read_a_half_written_cache_file(monkeypatch, tmp_path):
    """The first scheduled run crashed on this: one lookup read a page another was still saving."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from types import SimpleNamespace

    body = {"data": [dict(name=f"Fund {i}", ter=0.5) for i in range(4000)]}
    monkeypatch.setattr(amfi, "CACHE", tmp_path)
    monkeypatch.setattr(amfi, "_call", lambda *a, **k: SimpleNamespace(json=lambda: body))
    gate = Barrier(8)

    def lookups(_):
        for page in range(25):
            gate.wait(10)
            for _ in range(3):
                assert amfi._ter_page.__wrapped__("12-2026", page) == body

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lookups, range(8)))
    assert len(list(tmp_path.iterdir())) == 25      # no temporary files left behind
