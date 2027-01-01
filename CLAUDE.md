# Mutual fund portfolio manager

Code decides, Claude runs it and explains it. Design and reasons: `docs/design.md`. Settings: `config/plan.yaml`.

## Hard rules
- Never place, schedule or confirm an order. The user invests personally.
- Never commit holdings, plans or reports. This repository is public. They live in `private/` or `MFPM_PRIVATE`.
- Every fund name, amount and return in a report comes from the code. Never supply one from memory.
- If a command prints `Stopped:`, pass the reason on. Do not fill in missing data or work around the check.
- Do not change targets or rules because of news or recent returns. Change `config/plan.yaml` only when the user asks.
- Say plainly that results are estimates and past returns do not predict future ones.

## Monthly run
1. `pip install -q -r requirements.txt`, then `python -m mfpm plan`.
2. Send the report, leading with what to buy. Mention anything under "Needs attention" (including drift or March harvest prompts).
3. Only after the user says they have invested: `python -m mfpm confirm YYYY-MM --on YYYY-MM-DD`.
   If they bought something different, use `record` for each purchase instead, with units from their statement.

## Every January and July (half-yearly)
`python -m mfpm review` and `python -m mfpm audit`. Structural breaches (tracking lag, fee/BER hikes, AUM shrink/bloat) act immediately; active small-cap performance dips go on a 6-month watchlist first and trigger a switch only on 2 consecutive half-yearly flags. Explain any flag, watchlist note, AMC concentration, style R², and switching cost. After the user agrees, run `choose`.

## Every March (before March 25)
`python -m mfpm harvest`. Show the exact FIFO units to redeem and same-day re-buy to use the ₹1,25,000 tax-free Section 112A LTCG exemption. Never execute orders; record legs via `record` only after the user confirms.

## Statement reconciliation
The user runs `python -m mfpm import-cas path/to/cas.pdf` on their own computer. Never ask for the statement or its
password in a chat or cloud session: the password is often their PAN.

## Development
`python -m pytest -q`. Tests need no network. Write the failing test first.
