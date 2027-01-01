# Plan for review: AI-run mutual fund portfolio manager (India)

Please review this plan critically. It is self-contained. Specific questions are at the end.

## 1. Goal

One retail investor in India puts about ₹25,000 a month into mutual funds and wants something that acts like
a portfolio manager: which funds, how much in each, and when to change anything.

- Risk appetite: medium to high.
- No paid APIs and no broker login. The investor places every purchase personally.
- **Assumed, not yet confirmed by the investor:** 10+ year horizon, no existing mutual funds, emergency fund
  already in place, 30% tax slab.

## 2. Core idea

Fixed rules in code make every decision. The AI runs them on a schedule, explains the result and answers
questions. It never picks a fund, sets an amount or predicts markets.

Alternatives rejected: an AI that picks funds freely (not repeatable, and weak evidence), and a web dashboard
(more upkeep, no better decisions; possible later).

## 3. Target portfolio

| Category | Target | Per month | Type |
|---|---|---|---|
| Nifty 50 | 35% | ₹8,750 | index fund |
| Nifty Next 50 | 10% | ₹2,500 | index fund |
| Nifty Midcap 150 | 25% | ₹6,250 | index fund |
| Small cap | 10% | ₹2,500 | active fund |
| Gold | 10% | ₹2,500 | gold fund of fund |
| Corporate bond | 10% | ₹2,500 | debt fund |

That is 80% equity, 10% gold, 10% debt. All direct plans, growth option. Amounts are rounded to ₹100.

## 4. Rules

**Each month**
1. Value current holdings at the latest official prices.
2. Send new money to categories below target, in proportion to the gap. Nothing is sold.
3. No purchase under ₹500. The amounts always add up to exactly the month's contribution.
4. Show the portfolio against the same cash flows invested in a Nifty 50 index fund.
5. Flag if equity, gold or debt drifts more than 7.5 points from target.

**Choosing a fund**
- *Index and gold:* among funds with the same benchmark and at least ₹1,000 crore, take the smallest average
  shortfall against the benchmark over 3 and 5 years.
- *Small cap:* ₹2,000 to ₹50,000 crore in size, and ahead of its own benchmark over both 5 and 10 years. Then
  take the **cheapest**.
- *Corporate bond:* at least ₹5,000 crore, then take the **cheapest**.
- A fund already being bought is kept unless the yearly review flags it.

**Each year**
- Index or gold fund: flag if it lags the best equivalent by more than 0.25% a year.
- Active fund: flag if it trails its own benchmark over both 3 and 5 years.
- Any fund: flag if its size falls below half the minimum.
- Response to a flag: redirect new money, which triggers no tax. Suggest selling only if tax plus exit load is
  repaid within 3 years. The investor approves every change.

## 5. Evidence

**Own test on fund picking.** Month-end prices for about 1,100 equity schemes, 2009 to 2026, closed funds
included. Funds were ranked within category by six methods (3-year, 1-year and 6-month return, consistency,
information ratio, low volatility).
- About 30% of top-quarter funds stayed in the top quarter. Chance gives 25%.
- The best method added 0.6 to 0.7% a year, which was not statistically distinguishable from luck.

**Own simulation of the mix.** ₹25,000 a month, February 2013 to December 2026, ₹41.8 lakh invested, before tax:

| Mix | Final value | Return a year | Worst fall (month-end) | Worst 7-year SIP |
|---|---|---|---|---|
| Nifty 50 only | ₹99.5 lakh | 11.7% | 29% | 7.5% |
| 80/10/10 mix | ₹119.2 lakh | 14.0% | 23% | 9.1% |

**Replay through the actual software.** The real commands were run month by month from October 2019 to December
2026: 87 months, ₹21.75 lakh invested, before tax.

| | Final value | Return a year |
|---|---|---|
| This plan | ₹36.8 lakh | 14.2% |
| Same money in a Nifty 50 index fund | ₹32.5 lakh | 10.9% |

This mainly shows that the software works. It is not proof of future results: the funds were chosen with today's
knowledge, and the period starts just before the 2020 crash and recovery.

**Index or active?** Share of direct plans still open that beat their own benchmark over 10 years (AMFI,
31 December 2026): large cap 54%, mid cap 50%, small cap 92% (12 of 13). That is why only small cap is active.

**AI as stock picker.** A November 2026 preprint (arXiv 2611.19530) found no significant edge in 91 runs of six
models, and concluded they are more useful carrying out a builder's rules.

## 6. Known weaknesses

1. **The mix was chosen with hindsight.** Mid and small caps did unusually well from 2013 to 2026, and the
   simulation misses 2008, when average equity categories fell 54 to 66%. This mix could fall over 40%.
2. **The small-cap rule rests on thin evidence.** It covers 13 surviving funds, closed funds are missing, and
   the rule was set after seeing the data. SPIVA, as reported by Freefincal, says the opposite for a broader
   group: 82% of mid and small-cap funds trailed over 10 years. It uses different benchmarks and methods.
3. **Before 2019 the simulation uses average active mid and small-cap funds**, because index funds for those
   categories did not exist. That differs from what would be bought today.
4. **Live cost data covers finished months only**, and exit loads are assumed at 1% under 12 months.
5. **Fund overlap is not checked.** Free sources do not include holdings.
6. **Credit quality of the debt fund is not checked.** The rule looks only at size and cost.
7. **Tax rates come from published guides**, not the Act, and the estimate ignores surcharge.

## 7. Data (all free, no login)

| Need | Source |
|---|---|
| Daily prices | AMFI `NAVAll.txt` |
| Size, benchmark, 1/3/5/10-year returns | AMFI fund performance service |
| Expense ratio | AMFI expense ratio service |
| Price history | mfapi.in, with the latest days filled in from AMFI because mfapi.in runs about a week late |

The two AMFI services power its website but are not documented as public APIs, so they could change without
notice. Missing, old or mismatched data stops the run with a message. Nothing is guessed.

## 8. Software

Python, a few small modules, all settings in one file (`config/plan.yaml`).

| Command | Does |
|---|---|
| `plan` | this month's purchases and portfolio report |
| `confirm` | records the month as bought; refuses to record it twice |
| `record` | adds any other purchase or sale |
| `choose` | changes the fund used for future purchases |
| `review` | yearly check, with the tax cost of switching |

- **Schedule:** once a month Claude runs `plan` and sends the report; each January it also runs `review`.
- **Privacy:** the code repository is public, so holdings stay out of it. A private repository is proposed.

**Status:** working against live data, with 56 automated tests passing. Still to do: agree where holdings are
stored, then set the monthly schedule.

### What it would buy this month

Live output, prices of 31 December 2026. Amounts are rounded to ₹100.

| Category | Fund (direct, growth) | Amount | Why this one |
|---|---|---|---|
| Nifty 50 | Bandhan Nifty 50 Index | ₹8,800 | smallest shortfall: 0.18% a year, level with Navi |
| Nifty Next 50 | Kotak Nifty Next 50 Index | ₹2,500 | smallest shortfall: 0.27% a year |
| Midcap 150 | Motilal Oswal Nifty Midcap 150 Index | ₹6,200 | smallest shortfall: 0.22% a year |
| Small cap | Axis Small Cap | ₹2,500 | cheapest of 9 eligible: 0.69% a year |
| Gold | SBI Gold | ₹2,500 | smallest shortfall among gold funds |
| Corporate bond | HSBC Corporate Bond | ₹2,500 | cheapest of 9 eligible: 0.33% a year |

The corporate bond choice is a close call. The nine funds cost between 0.33% and 0.39%, and HSBC's ₹5,604 crore is
only just above the ₹5,000 crore minimum. Credit quality is not checked.

## 9. Questions for the reviewer

1. Is 80/10/10 sensible for medium to high risk over 10+ years? Is 35% in mid and small caps too much?
2. Should small cap be active, index, or dropped, given the conflicting evidence in section 6?
3. Is choosing the cheapest eligible fund the right tie-breaker for active and debt funds, when costs are this close?
4. Is a corporate bond fund the right 10%, or would a money market or short-duration fund, EPF or PPF do better
   after tax at a 30% slab?
5. Is it right never to sell for rebalancing, and only redirect new money? Does that still work once the
   portfolio is far larger than the monthly contribution?
6. Are the yearly review triggers too tight, too loose, or likely to cause needless switching?
7. Should there be international equity, or is leaving it out reasonable?
8. Which failure or risk is missing from section 6?
