# Mutual fund portfolio manager

Says which Indian mutual funds to buy each month and how much, using fixed rules and free public data.
It never places orders. For personal use; not investment advice.

    pip install -r requirements.txt
    python -m mfpm plan                                        # what to buy this month
    python -m mfpm confirm 2027-01 --on 2027-01-05             # record it once bought
    python -m mfpm review                                      # half-yearly (Jan & Jul) fund check + 2-strike watchlist
    python -m mfpm harvest                                     # March ₹1.25L tax-free LTCG harvest
    python -m mfpm audit                                       # AMC caps, style R² & tax audit
    python -m mfpm dashboard                                   # shareable page of what you own
    python -m mfpm import-cas cas.pdf                          # check against your statement (own computer only)
    python -m mfpm backtest --years 7                          # post-tax historical replay vs Nifty 50

Settings are in `config/plan.yaml`. How it decides, and why: `docs/design.md`.
Your holdings are kept in `private/`, which is never committed.
