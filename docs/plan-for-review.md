# Upgraded Plan & Review Resolutions: AI-run mutual fund portfolio manager (India)

This document incorporates the external critical review of v1 and records the implemented v2 rules,
live 31 December 2026 outputs, and verified post-tax replay results.

## 1. Confirmed investor profile

- Contribution: ₹25,000/month (Direct Plan, Growth option, non-Demat SOA via MFCentral / Kuvera / Groww / AMC).
- Risk appetite & horizon: medium to high, 7–10+ year horizon, 30% income tax slab.
- Zero paid APIs, zero broker login, zero automated order placement.

## 2. Upgraded target portfolio (5 sleeves, 80/10/10)

| Category | Target | Per month | Type | Tax class |
|---|---|---|---|---|
| Nifty 50 index | 45% | ₹11,300 | index fund | equity (12m LTCG, 12.5%) |
| Nifty Midcap 150 index | 25% | ₹6,200 | index fund | equity (12m LTCG, 12.5%) |
| Small cap (active) | 10% | ₹2,500 | active (`cheapest` within size cap) | equity (12m LTCG, 12.5%) |
| Gold | 10% | ₹2,500 | gold fund of fund | gold (24m LTCG, 12.5%) |
| Arbitrage (defensive) | 10% | ₹2,500 | arbitrage (`arbitrage`) | equity (12m LTCG, 12.5%) |

## 3. Live verified output (31 December 2026 prices)

Run via `python -m mfpm plan` and `python -m mfpm audit`:

| Category | Fund (Direct plan, Growth) | AMFI code | Amount | Why selected |
|---|---|---|---|---|
| Nifty 50 index | Navi Nifty 50 Index Fund | 149039 | ₹11,300 | 0.18%/yr shortfall (stability/AUM tie-break), AUM ₹4,449 Cr |
| Midcap 150 index | Motilal Oswal Nifty Midcap 150 Index Fund | 147622 | ₹6,200 | 0.22%/yr shortfall, AUM ₹4,284 Cr, 0% overlap with Nifty 50 |
| Small cap (active) | Invesco India Small Cap Fund | 145137 | ₹2,500 | lowest cost of 9 eligible, TER 0.62%, AUM ₹20,889 Cr |
| Gold | SBI Gold Fund | 119788 | ₹2,500 | 1.17%/yr shortfall, AUM ₹14,601 Cr |
| Arbitrage (defensive) | Invesco India Arbitrage Fund | 120401 | ₹2,500 | 3Y/5Y net 7.39%/yr, SEBI BER 0.34%, AUM ₹35,645 Cr |

**Live audit highlights (`python -m mfpm audit`):**
- **AMC concentration:** Navi 45.0% (single-sleeve core), Motilal Oswal 25.0%, Invesco 20.0% (under 35% cap), SBI 10.0%.
- **Equity overlap & style check:** Nifty 50 vs Midcap 150 = 0% stock overlap by NSE index construction; Invesco Small Cap 3Y style R² vs Nifty 50 + Midcap 150 = `0.86` (below 0.88 drift cap), AUM ₹20,889 Cr (below ₹25,000 Cr cap).
- **Defensive tax structure:** Arbitrage >12m effective LTCG = `13.00%` (+ shared ₹1,25,000/FY exemption) vs `31.20%` Section 50AA slab rate on Corporate Bond funds.

## 4. Verified post-tax historical replay (`python -m mfpm backtest --years 7`)

Live replay across the shared history window (`2021-08-05` to `2026-12-31`, 65 months, ₹16,25,000 invested,
including 0.005% stamp duty, annual March ₹1.25L FIFO LTCG harvesting, and terminal liquidation tax):

| | Pre-tax value | Pre-tax XIRR | Post-tax value | Post-tax XIRR |
|---|---|---|---|---|
| 5-fund 80/10/10 plan | ₹22,78,752 | 12.4% a year | ₹22,39,440 | 11.8% a year |
| Same money in Nifty 50 index | ₹20,31,054 | 8.2% a year | ₹20,12,874 | 7.9% a year |

- Worst fall from a peak, checked daily: `13.7%` (Nifty 50 only: `16.6%`). The period has no 2008-style crash.
- March LTCG harvests executed: `15` legs (`₹3,26,400` equity gains stepped up tax-free).
- Arbitrage tax saved vs 30%-slab debt fund on identical flows: `₹3,466` (compounds further over 10+ years).

*Caveat: Historical replays use today's selected funds and are estimates only; past returns do not predict future ones.*

## 5. Resolutions to the 8 review questions

1. **80/10/10 & mid/small exposure:** Folded Nifty Next 50 (which carries mid-cap-like ~22% volatility) into
   Nifty 50 (45% Nifty 50 / 25% Midcap 150 / 10% Small Cap), trimming hidden high-beta weight from 45% to 35%.
2. **Small cap active vs index:** Kept 10% active small cap because passive Nifty Smallcap 250 index funds
   suffer 0.9%–1.6%/yr tracking drag from illiquidity and lower-circuit stocks, while capping AUM at ₹25,000 Cr.
3. **Cheapest-TER tie-breaker:** Kept for small cap, but only among funds of ₹2,500–₹25,000 Cr that are ahead of their
   benchmark over 3 and 5 years. A past-performance score was tried and dropped because it did not help in a replay.
   On Arbitrage, capped SEBI 2026 Base Expense Ratio (`D_BER ≤ 0.45%`) because `D_TER` includes pass-through F&O STT
   already deducted from NAV returns.
4. **Corporate bond at 30% slab:** Replaced with Direct Arbitrage (`asset: debt`, `tax_class: equity`) to cut
   defensive-sleeve tax from 31.2% (Section 50AA) to 13.0% LTCG (>12m) with ₹1.25L shared exemption and T+1 liquidity.
5. **Inflow-only rebalancing at scale:** Implemented two-regime rebalancing: inflow-only normally, plus an
   LTCG-only, exit-load-free partial sell recommendation *only* when drift >7.5 pts *and* excess exceeds 9× monthly SIP.
6. **Review cadence & triggers:** Upgraded from annual to **half-yearly (January & July)** with split rules:
   structural/cost breaches (tracking lag, Arbitrage BER hike >0.45%, AUM shrink/bloat) act immediately in 1 check,
   while active small-cap performance dips require **2 consecutive half-yearly strikes** (stored in
   `private/watchlist.json`) plus rolling 3Y beat rate <50% before switching.
7. **International equity:** Kept out of automated monthly SIPs due to RBI's frozen \$7B overseas MF cap;
   10% Gold FoF already provides clean INR-depreciation hedging.
8. **Previously missing risks now handled in code:**
   - Annual March ₹1.25L FIFO tax-gain harvesting (`python -m mfpm harvest`).
   - Offline CAMS/KFintech CAS PDF reconciliation and Regular-plan detection (`python -m mfpm import-cas`).
   - AMC concentration cap (`max_amc_pct: 35`) using official AMC names parsed from `NAVAll.txt`.
   - Exact Section 111A/112A 15% equity surcharge cap, 4% cess, and FY realized LTCG tracking.
   - Automatic failover to `captn3m0/india-mutual-fund-ter-tracker` CSV when AMFI's undocumented TER API throttles.
   - Unified `is_direct_growth()` check blocking Income Distribution and Bonus plans in `choose`.

## 6. Software status

- **Tests:** 104 offline automated unit tests passing (`python -m pytest -q`, <1s, zero network).
- **Commands:** `plan`, `confirm`, `record`, `choose`, `review`, `harvest`, `audit`, `import-cas`, `backtest`.
