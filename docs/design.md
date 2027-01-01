# Mutual fund portfolio manager: design

Date: 2027-01-01

## Why
One person investing a fixed amount every month wants a portfolio manager that says which mutual
funds to hold, how much to put in each, and when something needs changing. Medium to high risk,
10+ year horizon (assumed).

## What it does
- **Monthly:** says exactly how much to put in each fund. New money goes to whatever is below target.
- **Yearly:** reviews each fund on size, cost and performance against its own benchmark.
- **Always:** compares the portfolio with the same money put into a plain Nifty 50 index fund.

## What it does not do
- Place orders, hold any broker login, or use the Kite API.
- Predict markets, time entries, or let a language model pick funds or amounts.
- Act as registered investment advice for anyone else.

## Approaches considered
1. **Rules in code, Claude runs and explains them (chosen).** Repeatable, testable, auditable.
2. Web dashboard. More upkeep, no better decisions. Possible later.
3. Claude picks funds freely. Rejected: not repeatable, and the evidence is against it.

## Evidence behind the rules
- Ranking funds on past performance within a category (6 methods, 2009-2026, dead funds included):
  ~30% of top-quartile funds stayed there against 25% by chance; best edge 0.6-0.7%/yr, not
  distinguishable from luck. So performance rank is never used to choose between active funds.
- AMFI data at 31-Dec-2026, direct plans still open, share beating own benchmark over 10 years:
  large cap 54%, mid cap 50%, small cap 92% (12 of 13). So large and mid use index funds and small
  cap uses an active fund. Caveat: closed funds are missing from this figure.

## Selection rules
- **Index funds and gold:** same benchmark, so choose the smallest average shortfall against the
  benchmark over 3 and 5 years. Needs the minimum size and both histories.
- **Active and debt funds:** must meet size and history limits (active must also be ahead of its
  benchmark over 5 and 10 years). Among those, choose the **cheapest**: cost is known in advance,
  future performance is not.
- **Stay put:** a fund already held is kept unless the review flags it. No churn for tiny gains.

## Structure
| File | Job |
|---|---|
| `config/plan.yaml` | every number and rule setting |
| `mfpm/config.py` | load and validate it |
| `mfpm/amfi.py` | download and parse AMFI / mfapi.in data |
| `mfpm/select.py` | choose and review funds |
| `mfpm/allocate.py` | split the month's money, detect drift |
| `mfpm/ledger.py` | transactions, units, lots |
| `mfpm/tax.py` | tax estimate before any suggested sale |
| `mfpm/returns.py` | money-weighted return, Nifty 50 comparison |
| `mfpm/report.py`, `mfpm/cli.py` | the report and the commands |

## Failure behaviour (must hold)
- Missing, stale or mismatched data stops the run with a clear message. Nothing is guessed.
- The month's amounts always add up to exactly the contribution.
- A month cannot be recorded twice by accident.
- A held fund that disappears (merged or renamed) is reported, not silently dropped.

## Privacy
This repository is public. Holdings live in `private/` (git-ignored) or wherever `MFPM_PRIVATE`
points, and are never committed here.
