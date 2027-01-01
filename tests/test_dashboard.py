"""The shareable page: every number comes from the ledger and published prices."""
import json
import re
from datetime import date, timedelta

import pytest

from mfpm import amfi, config, dashboard
from mfpm.manager import Manager

DAY = date(2027, 6, 1)
NAMES = {1: ("nifty50", "N50 Index Fund"), 2: ("gold", "Gold </script> Fund")}


@pytest.fixture
def make(monkeypatch, tmp_path):
    nav = lambda code, d: 100.0 + code * (d - date(2027, 1, 1)).days / 10
    hist = lambda c: [(date(2027, 1, 1) + timedelta(days=i), nav(1 if c not in NAMES else c, date(2027, 1, 1) + timedelta(days=i)))
                      for i in range((DAY - date(2027, 1, 1)).days + 1)]
    monkeypatch.setattr(amfi, "history", hist)
    monkeypatch.setattr(amfi, "prices", lambda: {
        c: dict(name=n, plan="Direct Plan", option="Growth", nav=nav(c, DAY), date=DAY, isin="X", amc="A") for c, (_, n) in NAMES.items()})
    return lambda: Manager(config.load(), DAY, tmp_path)


def test_before_any_purchase_it_shows_the_plan_and_says_nothing_is_bought(make):
    m = make()
    (m.folder / "plan-2027-06.json").write_text(json.dumps(dict(month="2027-06", amount=1000, buys=[
        dict(sleeve="nifty50", code=1, name="N50 Index Fund", amount=700), dict(sleeve="gold", code=2, name="G", amount=300)])))
    d = dashboard.build(m)
    assert d["funds"] == [] and d["series"] == [] and d["worth"] == 0
    assert d["plan"]["amount"] == 1000 and [b["amount"] for b in d["plan"]["buys"]] == [700, 300]


def test_totals_funds_and_chart_agree_with_the_ledger(make):
    m = make()
    m.record("nifty50", 1, "buy", 6000, date(2027, 1, 5))
    m.record("gold", 2, "buy", 4000, date(2027, 1, 5))
    m.record("nifty50", 1, "buy", 5000, date(2027, 3, 5))
    d = dashboard.build(m)
    assert d["put_in"] == pytest.approx(15000) == pytest.approx(sum(f["put_in"] for f in d["funds"]))
    assert d["worth"] == pytest.approx(sum(f["worth"] for f in d["funds"])) == pytest.approx(sum(h["value"] for h in m.holdings()))
    first, last = d["series"][0], d["series"][-1]
    assert first[0] == "2027-01-05" and first[1] == pytest.approx(10000, rel=1e-3) and first[2] == 10000
    assert last[0] == DAY.isoformat() and last[1] == pytest.approx(d["worth"]) and last[3] == pytest.approx(d["index_worth"])
    assert sum(f["share"] for f in d["funds"]) == pytest.approx(100)
    assert len(d["purchases"]) == 3 and d["purchases"][0]["date"] == "2027-03-05"


def test_selling_and_rebuying_the_same_day_does_not_change_the_gain(make):
    m = make()
    m.record("nifty50", 1, "buy", 10000, date(2027, 1, 5))
    before = dashboard.build(m)
    units = m.book.units()[1]
    worth = units * amfi.prices()[1]["nav"]
    m.record("nifty50", 1, "sell", worth, DAY, units)
    m.record("nifty50", 1, "buy", worth, DAY, units)
    after = dashboard.build(m)
    assert after["put_in"] == pytest.approx(before["put_in"]) and after["worth"] == pytest.approx(before["worth"])


def test_page_is_complete_and_fund_names_cannot_break_out_of_the_data(make):
    m = make()
    m.record("gold", 2, "buy", 4000, date(2027, 1, 5))
    page = dashboard.page(dashboard.build(m))
    assert page.startswith("<!DOCTYPE html>") and "__DATA__" not in page
    blob = re.search(r'<script id="data" type="application/json">(.*?)</script>', page, re.S).group(1)
    assert json.loads(blob)["funds"][0]["name"] == "Gold </script> Fund"
