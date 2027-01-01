"""Offline unit tests for institutional upgrades: quant, quality_active, arbitrage, AMC cap, tax harvest, rebalance, CAS & backtest."""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from mfpm import allocate, amfi, backtest, cas, cli, config, ledger, quant, report, select, tax
from mfpm.errors import DataError
from mfpm.manager import Manager


@pytest.fixture
def cfg():
    return config.load()


def _daily_series(start: date, days: int, annual_pct: float, wave_pct: float = 0.0, phase: float = 0.0):
    nav = 100.0
    daily = (1.0 + annual_pct / 100.0) ** (1.0 / 365.25) - 1.0
    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        shock = 1.0 + (wave_pct / 100.0) * math.sin(i / 45.0 + phase)
        out.append((d, round(nav * shock, 4)))
        nav *= 1.0 + daily
    return out


# --- config validation -------------------------------------------------------
def test_config_rejects_bad_tax_class_and_amc_cap(cfg):
    cfg["sleeves"]["arbitrage"]["tax_class"] = "crypto"
    with pytest.raises(DataError, match="tax_class"):
        config.validate(cfg)
    cfg["sleeves"]["arbitrage"]["tax_class"] = "equity"
    cfg["max_amc_pct"] = 0
    with pytest.raises(DataError, match="max_amc_pct"):
        config.validate(cfg)


# --- AMFI parsing, ISIN, Direct Growth & TER fallback ------------------------
NAVALL_RICH = """Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date

Open Ended Schemes(Hybrid Scheme - Arbitrage Fund)

Invesco Mutual Fund

120401;INF205K01KR8;-;Invesco India Arbitrage Fund;Direct Plan;Growth;38.12;31-Dec-2026
130787;INF205K01P68;-;Invesco India Arbitrage Fund;Direct Plan;Annual Bonus;38.10;31-Dec-2026

Groww Mutual Fund

153939;INF666M01MP7;-;Groww Nifty Midcap 150 Index Fund;Direct Plan;Growth;9.98;31-Dec-2026
153952;INF666M01MQ5;INF666M01MR3;Groww Nifty Midcap 150 Index Fund;Direct Plan;Income Distribution cum capital withdrawal;9.98;31-Dec-2026
"""


def test_parse_navall_extracts_amc_isin_and_rejects_bonus_and_income_dist():
    rows = amfi.parse_navall(NAVALL_RICH)
    assert rows[120401]["amc"] == "Invesco Mutual Fund"
    assert rows[120401]["isin"] == "INF205K01KR8"
    assert amfi.find_by_isin(rows, "INF205K01KR8") == 120401
    assert amfi.find_by_isin(rows, "INF205K01P68") is None
    assert amfi.is_direct_growth(rows[120401]) is True
    assert amfi.is_direct_growth(rows[130787]) is False
    assert amfi.is_direct_growth(rows[153952]) is False


def test_ter_fallback_used_when_amfi_ter_api_errors(monkeypatch):
    csv_text = (
        '"NSDL Scheme Code","Scheme Name","Regular Plan - Total TER (%)","Direct Plan - Total TER (%)"\n'
        '"X","Invesco India Small Cap Fund","1.80","0.45"\n'
    )
    monkeypatch.setattr(amfi, "_ter_page", lambda m, p: (_ for _ in ()).throw(DataError("AMFI down")))
    monkeypatch.setattr(amfi, "_ter_fallback", lambda on, kind="ter": amfi.parse_ter_fallback_csv(csv_text, kind=kind))
    amfi.cost.cache_clear()
    assert amfi.cost("Invesco India Small Cap Fund", date(2027, 1, 4)) == pytest.approx(0.45)
    amfi.cost.cache_clear()


# --- quant analytics ---------------------------------------------------------
def test_quant_rolling_beat_and_downside_capture():
    start = date(2020, 1, 1)
    bench = _daily_series(start, 2200, annual_pct=12.0, wave_pct=12.0)
    # Outperforming defensive fund: higher trend, smaller wave amplitude
    strong = _daily_series(start, 2200, annual_pct=18.0, wave_pct=7.0)
    rb = quant.rolling_beat_rate(strong, bench)
    assert rb is not None and rb["beat_pct"] > 90.0 and rb["median_alpha_pct"] > 4.0
    dr = quant.downside_risk(strong, bench)
    dr_bench = quant.downside_risk(bench, bench)
    assert dr is not None and dr["dcr_pct"] < 85.0 and dr["sortino"] > dr_bench["sortino"] and dr["max_dd_pct"] >= 0


def test_quant_negative_window_share_and_style_r2_and_overlap():
    start = date(2021, 1, 1)
    steady = _daily_series(start, 1500, annual_pct=7.0, wave_pct=0.0)
    choppy = _daily_series(start, 1500, annual_pct=5.0, wave_pct=15.0)
    assert quant.negative_window_share(steady) == 0.0
    assert quant.negative_window_share(choppy) > 0.2

    large = _daily_series(start, 1500, annual_pct=12.0, wave_pct=8.0, phase=0.0)
    mid = _daily_series(start, 1500, annual_pct=16.0, wave_pct=12.0, phase=1.2)
    closet = [(d, 0.5 * a + 0.5 * b) for (d, a), (_, b) in zip(large, mid)]
    assert quant.style_r2(closet, large, mid) > 0.95

    ov = quant.weighted_overlap(
        [{"isin": "INE040A01034", "weight_pct": 9.8}, {"isin": "INE009A01021", "weight_pct": 7.5}],
        [{"isin": "INE040A01034", "weight_pct": 8.1}, {"isin": "INE009A01021", "weight_pct": 6.0}],
    )
    assert ov == pytest.approx(14.1)


# --- selection rules & AMC cap -----------------------------------------------
def _mk_fund(name, size=10000, r3=15.0, r5=16.0, b3=10.0, b5=12.0, ir3=0.8, ir5=0.6, bench="NIFTY SMALLCAP 250 TRI"):
    return dict(
        name=name,
        benchmark=bench,
        size_cr=size,
        nav=50.0,
        r={1: r3, 3: r3, 5: r5, 10: r5},
        b={1: b3, 3: b3, 5: b5, 10: b5},
        ir={1: ir3, 3: ir3, 5: ir5, 10: ir5},
    )


def test_tracking_tie_band_breaks_ties_by_stability_and_size():
    sl = dict(rule="tracking", benchmark="NIFTY 50 TRI", min_size_cr=1000, tie_band_pct=0.02)
    # Both ~0.18% shortfall, but SteadyLarge has tighter 3Y/5Y gap and larger AUM
    wobbly = _mk_fund("Wobbly Nifty 50", size=1200, r3=9.90, r5=11.74, b3=10.0, b5=12.0, bench="NIFTY 50 TRI")
    steady = _mk_fund("Steady Nifty 50", size=15000, r3=9.82, r5=11.82, b3=10.0, b5=12.0, bench="NIFTY 50 TRI")
    el = select.eligible([wobbly, steady], sl)
    assert el[0]["name"] == "Steady Nifty 50"


def test_quality_active_rejects_bloated_smallcap_and_ranks_by_consistency_dcr_ir():
    sl = dict(rule="quality_active", min_size_cr=2500, max_size_cr=25000, must_beat_benchmark_years=[3, 5])
    bloated = _mk_fund("Axis Small Cap", size=31712, r3=12.3, r5=14.9, b3=8.5, b5=13.1, ir3=0.46, ir5=0.13)
    mediocre_cheap = _mk_fund("Cheap Weak Small Cap", size=18000, r3=10.0, r5=13.5, b3=8.5, b5=13.1, ir3=0.20, ir5=0.15)
    high_quality = _mk_fund("Quality Small Cap", size=12000, r3=18.0, r5=19.5, b3=8.5, b5=13.1, ir3=1.80, ir5=1.10)

    el = select.eligible([bloated, mediocre_cheap, high_quality], sl)
    assert [f["name"] for f in el] == ["Cheap Weak Small Cap", "Quality Small Cap"]

    metrics = {
        "Cheap Weak Small Cap": {"beat_pct": 55.0, "dcr_pct": 105.0},
        "Quality Small Cap": {"beat_pct": 92.0, "dcr_pct": 78.0},
    }
    winner = select.choose(el, sl, lambda ns: {"Cheap Weak Small Cap": 0.45, "Quality Small Cap": 0.65}, metrics_of=lambda cs: metrics)
    assert winner["name"] == "Quality Small Cap"
    assert "3Y roll beat 92%" in winner["_why"]


def test_arbitrage_works_with_null_amfi_benchmark_and_enforces_ter_cap():
    sl = dict(rule="arbitrage", min_size_cr=5000, max_ter_pct=0.45)
    f_null_bench = _mk_fund("ABSL Arbitrage", size=30000, r3=7.42, r5=6.99, b3=None, b5=None, bench="Nifty 50 Arbitrage TRI")
    f_best = _mk_fund("Invesco Arbitrage", size=35000, r3=7.47, r5=7.27, b3=7.46, b5=6.91, bench="Nifty 50 Arbitrage Index")
    f_expensive = _mk_fund("Pricey Arbitrage", size=20000, r3=7.90, r5=7.80, b3=None, b5=None, bench="Nifty 50 Arbitrage TRI")

    el = select.eligible([f_null_bench, f_best, f_expensive], sl)
    assert len(el) == 3
    winner = select.choose(
        el,
        sl,
        lambda ns: {"ABSL Arbitrage": 0.35, "Invesco Arbitrage": 0.37, "Pricey Arbitrage": 0.65},
        metrics_of=lambda cs: {c["name"]: {"neg_90d_share": 0.0} for c in cs},
    )
    assert winner["name"] == "Invesco Arbitrage"


def test_amc_concentration_cap_allows_single_45pct_sleeve_but_blocks_second():
    s45 = dict(target_pct=45)
    s10 = dict(target_pct=10)
    f_same = dict(name="Bandhan Small Cap")
    f_other = dict(name="DSP Small Cap")
    amc_fn = lambda f: f["name"].split()[0]

    allowed, relaxed = select.filter_by_amc([f_same], s45, {}, amc_fn, 35)
    assert len(allowed) == 1 and not relaxed

    # Now Bandhan already has 45%: adding a 10% sleeve must exclude Bandhan and pick DSP
    allowed2, relaxed2 = select.filter_by_amc([f_same, f_other], s10, {"Bandhan": 45.0}, amc_fn, 35)
    assert [f["name"] for f in allowed2] == ["DSP Small Cap"] and not relaxed2


def test_review_anti_whiplash_and_aum_bloat(cfg):
    rv = cfg["review"]
    sl = cfg["sleeves"]["smallcap"]
    best = _mk_fund("Best Small", size=12000, r3=18.0, r5=19.0)
    lagging_but_consistent = _mk_fund("Held Small", size=15000, r3=9.0, r5=11.0, b3=10.0, b5=12.0)
    assert select.review_fund(lagging_but_consistent, best, sl, rv, held_metrics={"beat_pct": 62.0}) is None
    assert select.review_fund(lagging_but_consistent, best, sl, rv, held_metrics={"beat_pct": 40.0}) is not None

    bloated = _mk_fund("Giant Small", size=40000, r3=15.0, r5=16.0)
    assert "liquidity cap" in select.review_fund(bloated, best, sl, rv)


# --- statutory tax, surcharge cap & FIFO harvest -----------------------------
def test_arbitrage_uses_equity_tax_and_surcharge_is_capped_at_15_pct(cfg):
    cfg["tax"]["surcharge_pct"] = 25
    on = date(2028, 6, 1)
    arb_sleeve = cfg["sleeves"]["arbitrage"]
    lots = [dict(date=date(2026, 1, 1), units=1000.0, cost=100000.0)]

    # Arbitrage gain ₹2,25,000 -> ₹1,00,000 taxable @ 12.5% * 1.15 (capped!) * 1.04
    res_arb = tax.on_sale(lots, 325.0, "debt", on, cfg, sleeve=arb_sleeve)
    assert res_arb["tax"] == pytest.approx(100000 * 0.125 * 1.15 * 1.04)
    assert res_arb["exit_load"] == 0.0

    # Pure debt gain ₹2,25,000 -> full 30% * 1.25 (uncapped!) * 1.04
    res_debt = tax.on_sale(lots, 325.0, "debt", on, cfg)
    assert res_debt["tax"] == pytest.approx(225000 * 0.30 * 1.25 * 1.04)


def test_realized_fy_equity_ltcg_and_fifo_harvest_stops_before_stcg(cfg):
    on = date(2028, 3, 20)
    # 1. Existing FY sale realized ₹25,000 equity LTCG
    rows = [
        dict(date=date(2026, 1, 5), sleeve="nifty50", code=1, name="N50", type="buy", amount=100000.0, units=100.0),
        dict(date=date(2027, 6, 5), sleeve="nifty50", code=1, name="N50", type="sell", amount=125000.0, units=100.0),
    ]
    realized = tax.realized_fy_equity_ltcg(rows, cfg["sleeves"], on)
    assert realized == pytest.approx(25000.0)

    # 2. Candidate has one old LTCG lot (+₹80k gain) followed by a newer STCG lot (<12m)
    lots = [
        dict(date=date(2026, 6, 1), units=100.0, cost=100000.0),  # +₹80k LTCG @ ₹1800
        dict(date=date(2027, 9, 1), units=100.0, cost=150000.0),  # STCG -> MUST STOP HERE
    ]
    plan = tax.plan_harvest(
        [dict(sleeve="nifty50", code=1, name="N50", price=1800.0, lots=lots, sleeve_cfg=cfg["sleeves"]["nifty50"])],
        on,
        cfg,
        realized_ltcg=realized,
    )
    assert plan["already_realized"] == pytest.approx(25000.0)
    assert plan["total_gain_harvested"] == pytest.approx(80000.0)
    assert len(plan["steps"]) == 1 and plan["steps"][0]["units"] == pytest.approx(100.0)
    assert plan["tax_saved"] == pytest.approx(80000 * 0.125 * 1.04)


# --- two-regime rebalancing --------------------------------------------------
def test_two_regime_rebalance_only_sells_when_excess_exceeds_9x_sip(cfg):
    on = date(2030, 1, 10)
    # Small portfolio: ₹5,00,000 total, 90% equity (+10 pts = ₹50k excess <= 9 * 25k = ₹2.25L) -> NO SELL
    small_vals = {"nifty50": 450000.0, "midcap": 0.0, "smallcap": 0.0, "gold": 25000.0, "arbitrage": 25000.0}
    small_held = [
        dict(sleeve="nifty50", code=1, name="N50", price=200.0, value=450000.0,
             lots=[dict(date=date(2027, 1, 1), units=2250.0, cost=250000.0)])
    ]
    assert allocate.plan_rebalance_sells(small_held, small_vals, cfg, on) == []

    # Large portfolio: ₹1 Cr total, 90% equity (+10 pts = ₹10L excess > ₹2.25L) -> LTCG PARTIAL SELL
    big_vals = {"nifty50": 9000000.0, "midcap": 0.0, "smallcap": 0.0, "gold": 500000.0, "arbitrage": 500000.0}
    big_held = [
        dict(sleeve="nifty50", code=1, name="N50", price=200.0, value=9000000.0,
             lots=[dict(date=date(2027, 1, 1), units=45000.0, cost=5000000.0)])
    ]
    sells = allocate.plan_rebalance_sells(big_held, big_vals, cfg, on)
    assert len(sells) == 1
    # Brings equity from 90% to 80 + 7.5/2 = 83.75% => ₹6,25,000 sell
    assert sells[0]["amount"] == pytest.approx(625000.0, rel=1e-3)
    assert sells[0]["exit_load"] == 0.0
    assert "gold" in sells[0]["reinvest_into"] and "arbitrage" in sells[0]["reinvest_into"]


# --- CAS PDF importer --------------------------------------------------------
def test_cas_importer_detects_regular_matches_isin_and_reconciles(cfg, monkeypatch):
    prices = amfi.parse_navall(NAVALL_RICH)
    fake_cas = {
        "statement_period": {"from": "2026-01-01", "to": "2026-12-31"},
        "folios": [
            {
                "schemes": [
                    {
                        "scheme": "HDFC Top 100 Fund - Regular Plan - Growth",
                        "isin": "INF179K01REGULAR",
                        "advisor": "ARN-12345",
                        "close": 120.5,
                        "valuation": {"units": 120.5, "value": 95000.0},
                        "transactions": [],
                    },
                    {
                        "scheme": "Invesco India Arbitrage Fund - Direct Plan Growth",
                        "isin": "INF205K01KR8",
                        "advisor": "DIRECT",
                        "close": 65.58,
                        "valuation": {"units": 65.58, "value": 2500.0},
                        "transactions": [
                            {"date": "2026-11-05", "amount": 2500.0, "units": 65.58},
                            {"date": "2026-11-05", "amount": 0.12, "units": None},  # stamp duty row
                        ],
                    },
                ]
            }
        ],
    }
    monkeypatch.setattr(cas, "read_cas_pdf", lambda path, pw: fake_cas)
    res = cas.inspect_cas("dummy.pdf", "secret", prices, cfg, existing_rows=[])
    assert len(res["regular_warnings"]) == 1
    assert len(res["new_rows"]) == 1
    assert res["new_rows"][0]["code"] == 120401 and res["new_rows"][0]["sleeve"] == "arbitrage"
    assert res["reconciliation"][0]["ok"] is True
    assert "Regular plan warning" in report.cas_report(res)


# --- walk-forward post-tax backtest ------------------------------------------
def test_backtest_computes_post_tax_xirr_harvest_and_arbitrage_tax_alpha(cfg):
    start = date(2022, 1, 1)
    end = date(2026, 12, 31)
    days = (end - start).days + 10
    hists = {
        "nifty50": _daily_series(start, days, 13.0, wave_pct=4.0),
        "midcap": _daily_series(start, days, 18.0, wave_pct=6.0),
        "smallcap": _daily_series(start, days, 20.0, wave_pct=8.0),
        "gold": _daily_series(start, days, 11.0, wave_pct=3.0),
        "arbitrage": _daily_series(start, days, 7.2, wave_pct=0.0),
    }
    bt = backtest.simulate(hists, hists["nifty50"], cfg, date(2022, 2, 1), end, harvest=True)
    assert bt["months"] >= 58
    assert bt["worth"] > bt["invested"]
    assert bt["post_tax_worth"] <= bt["worth"]
    assert bt["harvest_events"] >= 1
    assert bt["arbitrage_tax_saved_vs_debt"] > 0
    assert "Arbitrage tax saved" in report.backtest_report(bt)


# --- CLI & Manager integration -----------------------------------------------
def test_manager_set_choice_rejects_bonus_and_harvest_audit_cli(monkeypatch, tmp_path, capsys):
    cfg = config.load()
    day = date(2027, 3, 20)
    prices = {
        1: dict(name="N50", plan="Direct Plan", option="Growth", nav=200.0, date=day, isin="INF1", amc="AMC 1"),
        3: dict(name="M150", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF3", amc="AMC 3"),
        4: dict(name="SC", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF4", amc="AMC 4"),
        5: dict(name="Gold", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF5", amc="AMC 5"),
        6: dict(name="Arb", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF6", amc="AMC 6"),
        9: dict(name="Arb Bonus", plan="Direct Plan", option="Annual Bonus", nav=100.0, date=day, isin="INF9", amc="AMC 6"),
    }
    monkeypatch.setattr(amfi, "prices", lambda: prices)
    monkeypatch.setattr(amfi, "costs", lambda ns, on, kind="ter": {n: 0.3 for n in ns})
    monkeypatch.setattr(amfi, "history", lambda c: _daily_series(date(2021, 1, 1), 2280, 14.0 if c != 6 else 7.0))

    def perf(category, sub, on):
        sl = [(k, s) for k, s in cfg["sleeves"].items() if s["source"] == dict(category=category, sub_category=sub)]
        code_map = {"nifty50": 1, "midcap": 3, "smallcap": 4, "gold": 5, "arbitrage": 6}
        return [
            dict(
                name=prices[code_map[k]]["name"],
                benchmark=s.get("benchmark", "X"),
                size_cr=10000,
                nav=prices[code_map[k]]["nav"],
                r={1: 12.0, 3: 12.0, 5: 12.0, 10: 12.0},
                b={1: 10.0, 3: 10.0, 5: 10.0, 10: 10.0},
                ir={1: 0.7, 3: 0.7, 5: 0.7, 10: 0.7},
            )
            for k, s in sl
        ]

    monkeypatch.setattr(amfi, "performance", perf)
    m = Manager(cfg, day, tmp_path)
    with pytest.raises(DataError, match="direct growth"):
        m.set_choice("arbitrage", 9)

    # Seed an old profitable Nifty 50 lot so March plan surfaces harvest prompt
    m.book.add([dict(date=date(2025, 1, 5), sleeve="nifty50", code=1, name="N50", type="buy", amount=100000.0, units=1000.0)])
    p = m.plan()
    assert p["harvest"] is not None and p["harvest"]["total_gain_harvested"] == pytest.approx(100000.0)
    assert "March tax-gain harvest opportunity" in report.monthly(p, cfg)

    a = m.audit()
    assert "Fund house concentration" in report.audit_report(a)
    assert a["arb_ltcg_eff_pct"] == pytest.approx(13.0) and a["debt_slab_eff_pct"] == pytest.approx(31.2)


# --- additional edge-case & CLI coverage -------------------------------------
@pytest.mark.parametrize(
    "field,val,err",
    [
        ("sell_rebalance_months", 0, "sell_rebalance_months"),
        ("max_amc_pct", 105, "max_amc_pct"),
    ],
)
def test_config_additional_bounds(cfg, field, val, err):
    cfg[field] = val
    with pytest.raises(DataError, match=err):
        config.validate(cfg)


def test_config_rejects_negative_surcharge_and_bad_rule(cfg):
    cfg["tax"]["surcharge_pct"] = -1
    with pytest.raises(DataError, match="surcharge_pct"):
        config.validate(cfg)
    cfg["tax"]["surcharge_pct"] = 0
    cfg["sleeves"]["gold"]["rule"] = "magic"
    with pytest.raises(DataError, match="rule"):
        config.validate(cfg)


def test_tax_class_helper_defaults_to_asset(cfg):
    assert config.tax_class(cfg["sleeves"]["nifty50"]) == "equity"
    assert config.tax_class(cfg["sleeves"]["gold"]) == "gold"
    assert config.tax_class(cfg["sleeves"]["arbitrage"]) == "equity"


def test_amfi_amc_of_and_find_by_isin_case_insensitive():
    rows = amfi.parse_navall(NAVALL_RICH)
    assert amfi.find_by_isin(rows, "inf205k01kr8") == 120401
    assert amfi.amc_of(rows[120401]) == "Invesco Mutual Fund"
    assert amfi.amc_of("Bandhan Nifty 50 Index Fund") == "Bandhan Nifty"


def test_ter_fallback_used_when_amfi_returns_none(monkeypatch):
    csv_text = '"Scheme Name","Direct Plan - Total TER (%)"\n"New Direct Fund","0.28"\n'
    monkeypatch.setattr(amfi, "_amfi_cost_search", lambda n, on, kind="ter": None)
    monkeypatch.setattr(amfi, "_ter_fallback", lambda on, kind="ter": amfi.parse_ter_fallback_csv(csv_text, kind=kind))
    amfi.cost.cache_clear()
    assert amfi.cost("New Direct Fund", date(2027, 1, 4)) == pytest.approx(0.28)
    amfi.cost.cache_clear()


def test_quant_short_history_returns_none():
    short = [(date(2026, 1, 1) + timedelta(days=i), 100.0 + i) for i in range(20)]
    assert quant.rolling_beat_rate(short, short) is None
    assert quant.downside_risk(short, short) is None
    assert quant.negative_window_share(short) is None
    assert quant.style_r2(short, short, short) is None


def test_select_arbitrage_rejects_all_over_ter_cap():
    sl = dict(rule="arbitrage", min_size_cr=5000, max_ter_pct=0.45)
    f = _mk_fund("Pricey Arb", size=10000, r3=7.4, r5=7.0, b3=None, b5=None)
    with pytest.raises(DataError, match="TER"):
        select.choose([f], sl, lambda ns: {"Pricey Arb": 0.70})


def test_select_amc_cap_relaxes_gracefully_when_no_alternative():
    s10 = dict(target_pct=10)
    f_only = dict(name="Bandhan Gold")
    allowed, relaxed = select.filter_by_amc([f_only], s10, {"Bandhan": 45.0}, lambda f: "Bandhan", 35)
    assert allowed == [f_only] and relaxed is True


def test_review_arbitrage_lag_and_small_size(cfg):
    rv = cfg["review"]
    sl = cfg["sleeves"]["arbitrage"]
    best = _mk_fund("Best Arb", size=35000, r3=7.5, r5=7.2, b3=None, b5=None)
    ok_held = _mk_fund("OK Arb", size=20000, r3=7.3, r5=7.0, b3=None, b5=None)
    lag_held = _mk_fund("Lag Arb", size=20000, r3=6.8, r5=6.5, b3=None, b5=None)
    tiny_held = _mk_fund("Tiny Arb", size=1000, r3=7.5, r5=7.2, b3=None, b5=None)
    assert select.review_fund(ok_held, best, sl, rv) is None
    assert "behind" in select.review_fund(lag_held, best, sl, rv)
    assert "shrunk" in select.review_fund(tiny_held, best, sl, rv)


def test_plan_harvest_partial_lot_respects_buffer_and_ignores_gold(cfg):
    on = date(2028, 3, 25)
    # Single old lot with ₹2,00,000 gain; exemption ₹1,25,000 - ₹2,000 buffer = ₹1,23,000 target
    lots = [dict(date=date(2026, 1, 1), units=1000.0, cost=100000.0)]  # @ ₹300 => ₹2,00,000 gain
    cands = [
        dict(sleeve="gold", code=5, name="Gold", price=300.0, lots=lots, sleeve_cfg=cfg["sleeves"]["gold"]),
        dict(sleeve="nifty50", code=1, name="N50", price=300.0, lots=lots, sleeve_cfg=cfg["sleeves"]["nifty50"]),
    ]
    h = tax.plan_harvest(cands, on, cfg)
    assert len(h["steps"]) == 1 and h["steps"][0]["sleeve"] == "nifty50"
    assert h["total_gain_harvested"] == pytest.approx(123000.0, abs=1.0)
    assert h["steps"][0]["units"] == pytest.approx(1000.0 * 123000 / 200000, rel=1e-3)


def test_realized_fy_equity_ltcg_ignores_prior_fy_and_short_term(cfg):
    on = date(2028, 3, 20)
    rows = [
        dict(date=date(2025, 1, 1), sleeve="nifty50", code=1, name="N50", type="buy", amount=100000.0, units=100.0),
        dict(date=date(2027, 2, 1), sleeve="nifty50", code=1, name="N50", type="sell", amount=150000.0, units=50.0),  # prior FY!
        dict(date=date(2027, 8, 1), sleeve="nifty50", code=1, name="N50", type="buy", amount=100000.0, units=50.0),
        dict(date=date(2028, 1, 1), sleeve="nifty50", code=1, name="N50", type="sell", amount=120000.0, units=50.0),  # consumes remaining 50 from 2025 (>12m) -> +70k
    ]
    assert tax.realized_fy_equity_ltcg(rows, cfg["sleeves"], on) == pytest.approx(70000.0)


def test_drift_reports_sip_months_to_fix(cfg):
    vals = {"nifty50": 800000.0, "midcap": 100000.0, "smallcap": 0.0, "gold": 50000.0, "arbitrage": 50000.0}
    hits = {d["asset"]: d for d in allocate.drift(vals, cfg)}
    # Equity is 90% vs 80% target on ₹10L => ₹1,00,000 excess
    assert hits["equity"]["excess_inr"] == pytest.approx(100000.0)
    assert hits["equity"]["sip_months_to_fix"] == pytest.approx(100000.0 / cfg["monthly_amount"])


def test_cas_deduplicates_existing_rows_and_apply_writes_ledger(cfg, monkeypatch, tmp_path):
    prices = amfi.parse_navall(NAVALL_RICH)
    monkeypatch.setattr(amfi, "prices", lambda: prices)
    monkeypatch.setattr(amfi, "latest_date", lambda p: date(2026, 12, 31))
    fake_cas = {
        "statement_period": {},
        "folios": [
            {
                "schemes": [
                    {
                        "scheme": "Invesco India Arbitrage Fund - Direct Plan Growth",
                        "isin": "INF205K01KR8",
                        "advisor": "DIRECT",
                        "close": 65.58,
                        "valuation": {"units": 65.58, "value": 2500.0},
                        "transactions": [{"date": "2026-11-05", "amount": 2500.0, "units": 65.58}],
                    }
                ]
            }
        ],
    }
    monkeypatch.setattr(cas, "read_cas_pdf", lambda path, pw: fake_cas)
    m = Manager(cfg, date(2027, 1, 2), tmp_path)
    dry = m.import_cas("dummy.pdf", "pw", apply=False)
    assert len(dry["new_rows"]) == 1 and not dry["applied"] and m.book.rows() == []

    applied = m.import_cas("dummy.pdf", "pw", apply=True)
    assert applied["applied"] and len(m.book.rows()) == 1

    # Re-importing the same CAS finds 0 new rows (idempotent!)
    again = m.import_cas("dummy.pdf", "pw", apply=True)
    assert again["new_rows"] == [] and len(m.book.rows()) == 1


@pytest.mark.parametrize(
    "argv,needle",
    [
        (["plan"], "Portfolio plan"),
        (["review"], "Half-yearly fund review"),
        (["harvest"], "Tax-free LTCG harvest plan"),
        (["audit"], "Portfolio audit"),
        (["backtest", "--years", "3"], "Portfolio replay"),
    ],
)
def test_cli_subcommands_end_to_end(monkeypatch, tmp_path, capsys, argv, needle):
    cfg = config.load()
    day = date(2027, 1, 4)
    monkeypatch.setenv("MFPM_PRIVATE", str(tmp_path))
    prices = {
        1: dict(name="N50", plan="Direct Plan", option="Growth", nav=200.0, date=day, isin="INF1", amc="AMC 1"),
        3: dict(name="M150", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF3", amc="AMC 3"),
        4: dict(name="SC", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF4", amc="AMC 4"),
        5: dict(name="Gold", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF5", amc="AMC 5"),
        6: dict(name="Arb", plan="Direct Plan", option="Growth", nav=100.0, date=day, isin="INF6", amc="AMC 6"),
        120716: dict(name="UTI N50", plan="Direct Plan", option="Growth", nav=200.0, date=day, isin="INF0", amc="UTI"),
    }
    monkeypatch.setattr(amfi, "prices", lambda: prices)
    monkeypatch.setattr(amfi, "costs", lambda ns, on, kind="ter": {n: 0.3 for n in ns})
    monkeypatch.setattr(amfi, "history", lambda c: _daily_series(date(2022, 1, 1), 1835, 13.0 if c != 6 else 7.0))

    def perf(category, sub, on):
        sl = [(k, s) for k, s in cfg["sleeves"].items() if s["source"] == dict(category=category, sub_category=sub)]
        code_map = {"nifty50": 1, "midcap": 3, "smallcap": 4, "gold": 5, "arbitrage": 6}
        return [
            dict(
                name=prices[code_map[k]]["name"],
                benchmark=s.get("benchmark", "X"),
                size_cr=10000,
                nav=prices[code_map[k]]["nav"],
                r={1: 12.0, 3: 12.0, 5: 12.0, 10: 12.0},
                b={1: 10.0, 3: 10.0, 5: 10.0, 10: 10.0},
                ir={1: 0.7, 3: 0.7, 5: 0.7, 10: 0.7},
            )
            for k, s in sl
        ]

    monkeypatch.setattr(amfi, "performance", perf)

    class FixedDT:
        @staticmethod
        def now(tz=None):
            from datetime import datetime
            return datetime(2027, 1, 4, 12, 0, tzinfo=tz)

    monkeypatch.setattr(cli, "datetime", FixedDT)
    rc = cli.main(argv)
    assert rc == 0
    assert needle in capsys.readouterr().out


def test_amfi_ber_vs_ter_cost_kind(monkeypatch):
    page = lambda month, n: dict(
        meta=dict(pageCount=1),
        data=[dict(Scheme_Name="Invesco India Arbitrage Fund", TER_Date="2026-11-30", D_BER="0.34", D_TER="2.15")],
    )
    monkeypatch.setattr(amfi, "_ter_page", page)
    monkeypatch.setattr(amfi, "_ter_fallback", lambda on, kind="ter": {})
    amfi.cost.cache_clear()
    assert amfi.cost("Invesco India Arbitrage Fund", date(2027, 1, 4), kind="ter") == pytest.approx(2.15)
    assert amfi.cost("Invesco India Arbitrage Fund", date(2027, 1, 4), kind="ber") == pytest.approx(0.34)
    amfi.cost.cache_clear()

    csv_text = (
        '"Scheme Name","Direct Plan - Base Expense Ratio (BER) (%)","Direct Plan - Total TER (%)"\n'
        '"Kotak Arbitrage Fund","0.34","2.29"\n'
    )
    assert amfi.parse_ter_fallback_csv(csv_text, kind="ber")["kotakarbitragefund"] == pytest.approx(0.34)
    assert amfi.parse_ter_fallback_csv(csv_text, kind="ter")["kotakarbitragefund"] == pytest.approx(2.29)


def test_half_yearly_watchlist_idempotent_two_strikes_and_reset(monkeypatch, tmp_path):
    cfg = config.load()
    state = dict(day=date(2027, 1, 5), sc_lag=True)

    def prices():
        d = state["day"]
        return {
            4: dict(name="Held Small", plan="Direct Plan", option="Growth", nav=100.0, date=d, isin="INF4", amc="AMC 4"),
            8: dict(name="Better Small", plan="Direct Plan", option="Growth", nav=120.0, date=d, isin="INF8", amc="AMC 8"),
        }

    def perf(category, sub, on):
        if (category, sub) != (1, 6):
            return []
        held_r = 7.0 if state["sc_lag"] else 15.0
        return [
            dict(name="Held Small", benchmark="NIFTY SMALLCAP 250 TRI", size_cr=10000, nav=100.0,
                 r={1: held_r, 3: held_r, 5: held_r, 10: held_r}, b={1: 10.0, 3: 10.0, 5: 12.0, 10: 12.0},
                 ir={1: -0.2, 3: -0.2, 5: -0.2, 10: -0.2}),
            dict(name="Better Small", benchmark="NIFTY SMALLCAP 250 TRI", size_cr=10000, nav=120.0,
                 r={1: 18.0, 3: 18.0, 5: 18.0, 10: 18.0}, b={1: 10.0, 3: 10.0, 5: 12.0, 10: 12.0},
                 ir={1: 1.2, 3: 1.2, 5: 1.2, 10: 1.2}),
        ]

    monkeypatch.setattr(amfi, "prices", prices)
    monkeypatch.setattr(amfi, "performance", perf)
    monkeypatch.setattr(amfi, "costs", lambda ns, on, kind="ter": {n: 0.5 for n in ns})
    # Flat short history so rolling_beat_rate returns None and trails trigger performance flag
    monkeypatch.setattr(amfi, "history", lambda c: [(state["day"] - timedelta(days=i), 100.0) for i in range(10, -1, -1)])

    m = Manager(cfg, state["day"], tmp_path)
    m.book.add([dict(date=date(2025, 1, 5), sleeve="smallcap", code=4, name="Held Small", type="buy", amount=50000.0, units=500.0)])

    # 1. Strike 1 in 2027-H1 -> watchlist only, no switch reason yet
    r1 = m.review()
    assert r1[0]["reason"] is None and "strike 1 of 2, 2027-H1" in r1[0]["watchlist"]
    assert "on 6-month watchlist" in report.yearly(r1, cfg)

    # 2. Re-running in same half-year (2027-02-10, still 2027-H1) is idempotent (stays strike 1)
    state["day"] = date(2027, 2, 10)
    r1b = Manager(cfg, state["day"], tmp_path).review()
    assert r1b[0]["reason"] is None and "strike 1 of 2, 2027-H1" in r1b[0]["watchlist"]

    # 3. Recovery in 2027-H2 resets the watchlist completely
    state["day"] = date(2027, 7, 5)
    state["sc_lag"] = False
    r_ok = Manager(cfg, state["day"], tmp_path).review()
    assert r_ok[0]["reason"] is None and r_ok[0]["watchlist"] is None

    # 4. New dip in 2028-H1 starts fresh at strike 1, then 2028-H2 confirms strike 2 switch!
    state["day"] = date(2028, 1, 5)
    state["sc_lag"] = True
    r_s1 = Manager(cfg, state["day"], tmp_path).review()
    assert r_s1[0]["reason"] is None and "strike 1 of 2, 2028-H1" in r_s1[0]["watchlist"]

    state["day"] = date(2028, 7, 5)
    r_s2 = Manager(cfg, state["day"], tmp_path).review()
    assert r_s2[0]["watchlist"] is None
    assert "2028-H1, 2028-H2" in r_s2[0]["reason"]
    assert r_s2[0]["best"]["code"] == 8 and "sell" in r_s2[0]


def test_arbitrage_ber_hike_acts_immediately_without_watchlist(cfg):
    rv = cfg["review"]
    sl = cfg["sleeves"]["arbitrage"]
    best = _mk_fund("Best Arb", size=30000, r3=7.4, r5=7.1, b3=None, b5=None)
    held = _mk_fund("Hiked Arb", size=20000, r3=7.3, r5=7.0, b3=None, b5=None)
    reason, kind = select.review_fund_detailed(held, best, sl, rv, held_cost=0.60)
    assert kind == "structural" and "0.60%" in reason
