# Mutual fund portfolio manager

Says which Indian mutual funds to buy each month and how much, using fixed rules and free public data.
It never places orders. For personal use; not investment advice.

    pip install -r requirements.txt
    python -m mfpm plan                                # what to buy this month
    python -m mfpm confirm 2027-01 --on 2027-01-05     # record it once bought
    python -m mfpm review                              # yearly fund check

Settings are in `config/plan.yaml`. How it decides, and why: `docs/design.md`.
Your holdings are kept in `private/`, which is never committed.
