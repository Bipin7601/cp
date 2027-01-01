# Mutual fund portfolio manager: design

Date: 2027-01-01 (v2 — institutional upgrade)

## Why
One retail investor in India investing ₹20,000/month wants a deterministic portfolio manager that says
which mutual funds to hold, how much to put in each, when to harvest taxes, and when anything needs
changing. Confirmed profile: medium-to-high risk, 7–10+ year horizon, 30% income tax slab, non-Demat
Statement of Account (SOA) execution (MFCentral / Kuvera / Groww / AMC direct).

## What it does
- **Monthly (`plan`):** allocates new money strictly to underweight sleeves (zero-tax inflow rebalancing),
  surfaces February/March ₹1.25L tax-gain harvesting opportunities, and suggests LTCG-only partial
  sell-rebalancing *only* when an asset class drifts >7.5 points *and* excess exceeds 9× monthly SIP.
- **Half-yearly — January & July (`review` & `audit`):** checks tracking shortfall, Arbitrage BER hikes,
  AUM shrink/bloat (all act immediately on 1 check), AMC concentration (≤35% multi-sleeve cap),
  Small-Cap style R² vs Large/Mid, and applies a 2-strike 6-month watchlist (`private/watchlist.json`)
  before switching an active fund on performance alone.
- **March (`harvest`):** computes exact FIFO >12-month, zero-exit-load equity units to redeem and
  same-day re-buy to step up cost basis under the ₹1,25,000/FY Section 112A LTCG exemption.
- **Statement sync (`import-cas`):** reads a CAMS/KFintech statement on your own computer, corrects recorded
  purchases to the registrar's dates and units, adds missing ones, and saves nothing unless the units reconcile.
  Flags Regular plans.
- **Post-tax replay (`backtest`):** replays the configured plan month-by-month with 0.005% stamp duty,
  March ₹1.25L LTCG harvesting, terminal liquidation tax, and Arbitrage-vs-Debt tax alpha.

## What it does not do
- Place orders, hold any broker login, or use the Kite API.
- Predict markets, time entries, or let a language model invent fund names, NAVs, or amounts.
- Act as registered investment advice for anyone else.

## Portfolio structure (5 sleeves, 80/10/10)
| Sleeve | Target | Asset (risk) | Tax class | Rule |
|---|---|---|---|---|
| `nifty50` | 45% | equity | equity | `tracking` (3Y/5Y shortfall + 0.02% stability/AUM tie-break) |
| `midcap` | 25% | equity | equity | `tracking` (0% stock overlap with Nifty 50 by NSE index rules) |
| `smallcap` | 10% | equity | equity | `cheapest` (₹2,500–₹25,000 Cr, ahead of benchmark over 3Y and 5Y, then lowest TER) |
| `gold` | 10% | gold | gold | `tracking` (Direct Growth FoF, 24-month LTCG clock) |
| `arbitrage` | 10% | debt | equity | `arbitrage` (≥₹5,000 Cr, SEBI BER ≤0.45%, highest 3Y/5Y net return, ≤5% neg 90d windows) |

## Key institutional upgrades over v1
1. **Arbitrage replaces Corporate Bond (Section 50AA fix):** At a 30% slab (+4% cess = 31.2%), pure debt
   funds lose nearly a third of every rupee gained regardless of holding period. Arbitrage funds carry
   `asset: debt` for 80/10/10 drift monitoring but `tax_class: equity` for Section 112A taxation
   (13.0% effective LTCG >12m + shared ₹1.25L/FY exemption, 1-month 0.25% exit load).
2. **SEBI 2026 BER vs Total TER for Arbitrage:** Under SEBI's 2026 disclosure rules, Arbitrage `D_TER`
   includes ~0.9%–1.8% pass-through NSE F&O STT (`D_StatutoryLevies`) already deducted from NAV returns.
   Capping `D_BER` (Base Expense Ratio, `cost_kind: ber`) at 0.45% controls the AMC's fee without
   penalizing active-roll funds that earn higher net spreads.
3. **Small cap: size cap, then lowest cost.** Funds above ₹25,000 Cr are excluded, because SEBI's slab-based TER
   makes the largest ones artificially cheapest. A score built on past performance (`quality_active`) was tried
   and dropped: in an approximate replay (2011-2026, dead funds included, no cost or size data) its top small-cap
   pick trailed the category average over the next year, within the range of chance. Review frequency (quarterly,
   half-yearly, yearly) changed returns by only about 0.3% a year or less.
4. **Half-yearly review with 2-strike active watchlist & two-regime rebalancing:** Reviewing in January
   and July catches mid-year AMC fee/BER hikes, tracking decay, and small-cap AUM bloat within ≤6 months,
   while active performance dips require 2 consecutive half-yearly strikes (plus rolling 3Y beat rate <50%)
   to prevent folio clutter and whipsaw. Large portfolios (>9× monthly SIP excess beyond 7.5pt drift)
   get an LTCG-only partial sell option when monthly SIPs alone can no longer restore balance.
5. **Resilient free data:** AMFI `NAVAll.txt` (capturing official AMC and ISIN), AMFI `fundperformance`
   (including official `ir3YrDirect`/`ir5YrDirect`), AMFI TER API with automatic failover to
   `captn3m0/india-mutual-fund-ter-tracker` CSV, and `mfapi.in` bridged with AMFI's recent NAV history.

## Structure
| File | Job |
|---|---|
| `config/plan.yaml` | every number, sleeve rule, tax rate, and cap |
| `mfpm/config.py` | load and validate config, resolve `tax_class` |
| `mfpm/amfi.py` | AMFI prices/AMC/ISIN, performance/IR, TER/BER + CSV fallback, bridged history cache |
| `mfpm/quant.py` | daily-NAV 3Y rolling beat rate, downside capture, Sortino, negative 90d check, style R², overlap |
| `mfpm/dashboard.py`, `dashboard.html` | one page of holdings, growth and purchases, written to `private/` |
| `mfpm/select.py` | `tracking`, `quality_active`, `arbitrage`, `cheapest`, AMC cap, anti-whiplash review |
| `mfpm/allocate.py` | inflow-only monthly split, drift diagnostics (`sip_months_to_fix`), LTCG sell-rebalance |
| `mfpm/ledger.py` | CSV ledger, 0.005% stamp duty, FIFO lots |
| `mfpm/tax.py` | FY 2026-27 LTCG/STCG, 15% equity surcharge cap, realized FY LTCG tracker, FIFO March harvester |
| `mfpm/cas.py` | offline `casparser` CAMS/KFintech CAS PDF audit, Regular-plan detector, unit reconciler |
| `mfpm/backtest.py` | pre-tax & post-tax monthly replay with March harvesting and Arbitrage-vs-Debt tax comparison |
| `mfpm/returns.py` | money-weighted XIRR and Nifty 50 same-cash-flow benchmark |
| `mfpm/manager.py`, `mfpm/report.py`, `mfpm/cli.py` | orchestration, plain-language Markdown reports, CLI |

## Failure behaviour (must hold)
- Missing, stale or mismatched data stops the run with `Stopped:` and a clear reason. Nothing is guessed.
- Monthly purchase amounts always add up to exactly the contribution and respect `min_purchase`.
- A month cannot be confirmed twice by accident; `choose` rejects Regular, IDCW, Dividend, Payout, and Bonus plans.
- A held fund that disappears (merged or renamed) stops the run rather than silently dropping units.

## Privacy
This repository is public. Holdings, plans, and reports live in `private/` (git-ignored) or wherever
`MFPM_PRIVATE` points, and are never committed here.
