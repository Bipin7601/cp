"""The whole monthly cycle, with fake market data in place of the network."""
from datetime import date, timedelta

import pytest

from mfpm import amfi, config, report
from mfpm.errors import DataError
from mfpm.manager import Manager

DAY = date(2027, 1, 4)
CODES = {"nifty50": 1, "midcap": 3, "smallcap": 4, "gold": 5, "arbitrage": 6}


@pytest.fixture
def world(monkeypatch, tmp_path):
    cfg = config.load()
    nav = {c: 10.0 * c for c in [*CODES.values(), 7]}
    w = dict(nav=nav, lag=0.0, cfg=cfg, dir=tmp_path, hide=set())

    def prices():
        return {
            c: dict(
                name=f"Fund {c}",
                plan="Direct Plan",
                option="Growth",
                nav=n,
                date=DAY,
                isin=f"INF000K000{c:02d}",
                amc=f"AMC {c} Mutual Fund",
            )
            for c, n in w["nav"].items()
            if c not in w["hide"]
        }

    def perf(category, sub, on):
        sl = [(k, s) for k, s in cfg["sleeves"].items() if s["source"] == dict(category=category, sub_category=sub)]
        mk = lambda c, s, r: dict(
            name=f"Fund {c}",
            benchmark=s.get("benchmark", "X"),
            size_cr=10000,
            nav=w["nav"][c],
            r={1: r, 3: r, 5: r, 10: r},
            b={1: 10.0, 3: 10.0, 5: 10.0, 10: 10.0},
            ir={1: 0.6, 3: 0.6, 5: 0.6, 10: 0.6},
        )
        out = [
            mk(CODES[k], s, (9.9 if s["rule"] == "tracking" else 11.0) - (w["lag"] if k == "midcap" else 0))
            for k, s in sl
        ]
        return out + [mk(7, cfg["sleeves"]["midcap"], 9.8)] if sub == 38 else out

    monkeypatch.setattr(amfi, "prices", prices)
    monkeypatch.setattr(amfi, "performance", perf)
    monkeypatch.setattr(amfi, "costs", lambda ns, on, kind="ter": {n: 0.3 for n in ns})
    monkeypatch.setattr(
        amfi, "history", lambda c: [(DAY - timedelta(days=400 - i), w["nav"].get(c, 10.0)) for i in range(401)]
    )
    w["m"] = lambda day=DAY: Manager(cfg, day, tmp_path)
    return w


def test_first_month_then_confirm_then_second_plan(world):
    p = world["m"]().plan()
    assert {b["sleeve"]: b["code"] for b in p["buys"]} == CODES and sum(b["amount"] for b in p["buys"]) == world["cfg"]["monthly_amount"]
    assert p["score"] is None
    world["m"]().confirm("2027-01", DAY)
    with pytest.raises(DataError, match="already recorded"):
        world["m"]().confirm("2027-01", DAY)
    q = world["m"]().plan()
    assert q["recorded"] and sum(q["values"].values()) == pytest.approx(world["cfg"]["monthly_amount"], rel=1e-3)
    assert not any(b["new"] for b in q["buys"])
    assert "already recorded" in report.monthly(q, world["cfg"])


def test_failed_confirm_records_nothing(world, monkeypatch):
    world["m"]().plan()
    real = amfi.history
    monkeypatch.setattr(amfi, "history", lambda c: [] if c == 6 else real(c))
    with pytest.raises(DataError):
        world["m"]().confirm("2027-01", DAY)
    assert world["m"]().holdings() == []


def test_held_fund_is_kept_even_if_another_becomes_best(world):
    world["m"]().plan()
    world["m"]().confirm("2027-01", DAY)
    world["lag"] = 5.0
    assert {b["sleeve"]: b["code"] for b in world["m"]().plan()["buys"]}["midcap"] == 3


def test_review_flags_laggard_and_choice_redirects_new_money(world):
    world["m"]().plan()
    world["m"]().confirm("2027-01", DAY)
    assert all(r["reason"] is None for r in world["m"]().review())
    world["lag"] = 1.0
    bad = [r for r in world["m"]().review() if r["reason"]]
    assert [r["code"] for r in bad] == [3] and bad[0]["best"]["code"] == 7
    assert "Fund 7" in report.yearly(bad, world["cfg"])
    world["m"]().set_choice("midcap", 7)
    buys = {b["sleeve"]: b["code"] for b in world["m"]().plan(200000)["buys"]}
    assert buys["midcap"] == 7
    assert {h["code"] for h in world["m"]().holdings()} >= {3}


def test_merged_fund_stops_the_run(world):
    world["m"]().plan()
    world["m"]().confirm("2027-01", DAY)
    world["hide"] = {3}
    with pytest.raises(DataError, match="merged or renamed"):
        world["m"]().plan()


def test_choice_must_be_a_real_direct_growth_plan(world):
    with pytest.raises(DataError):
        world["m"]().set_choice("midcap", 999)
    with pytest.raises(DataError):
        world["m"]().set_choice("nonsense", 1)


def test_future_dates_refused(world):
    with pytest.raises(DataError, match="future"):
        world["m"]().record("gold", 5, "buy", 1000, DAY + timedelta(days=1))


def test_stale_prices_stop_the_run(world):
    with pytest.raises(DataError, match="old"):
        world["m"](DAY + timedelta(days=30))


def test_goal_near_warning(world):
    world["cfg"]["goal_year"] = 2030
    assert "2030" in report.monthly(world["m"]().plan(), world["cfg"])


def test_cost_search_finds_first_last_and_missing(monkeypatch):
    names = [f"Fund {i:03d}" for i in range(50)]
    pages = [names[i:i + 7] for i in range(0, 50, 7)]
    page = lambda month, n: dict(
        meta=dict(pageCount=len(pages)),
        data=[
            dict(Scheme_Name=x, TER_Date=d, D_TER=t)
            for x in pages[n - 1]
            for d, t in (("2026-12-01", "9"), ("2026-12-31", "0.5"))
        ],
    )
    monkeypatch.setattr(amfi, "_ter_page", page)
    monkeypatch.setattr(amfi, "_ter_fallback", lambda on, kind="ter": {})
    amfi.cost.cache_clear()
    assert [amfi.cost(n, DAY) for n in ("Fund 000", "Fund 049", "Fund 023")] == [0.5] * 3
    assert amfi.cost("Fund 023b", DAY) is None
    amfi.cost.cache_clear()


def test_rupee_grouping():
    assert [report.rupees(x) for x in (0, 999, 25000, 1234567, -150000)] == [
        "₹0",
        "₹999",
        "₹25,000",
        "₹12,34,567",
        "-₹1,50,000",
    ]
