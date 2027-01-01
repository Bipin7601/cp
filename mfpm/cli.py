"""Commands:

    python -m mfpm plan [--amount 25000]            what to buy this month
    python -m mfpm confirm 2027-01 --on 2027-01-05  record that month's plan as bought
    python -m mfpm record gold 119788 buy 5000 --on 2027-01-05 [--units 133.5]
    python -m mfpm choose midcap 147622             use this fund for future purchases
    python -m mfpm review                           yearly check of every fund held
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone

from . import config, report
from .errors import DataError
from .manager import Manager

IST = timezone(timedelta(hours=5, minutes=30))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mfpm", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--amount", type=int)
    a = sub.add_parser("confirm")
    a.add_argument("month")
    a.add_argument("--on", type=date.fromisoformat, required=True)
    a = sub.add_parser("record")
    a.add_argument("sleeve")
    a.add_argument("code", type=int)
    a.add_argument("type", choices=["buy", "sell"])
    a.add_argument("amount", type=float)
    a.add_argument("--on", type=date.fromisoformat, required=True)
    a.add_argument("--units", type=float)
    a = sub.add_parser("choose")
    a.add_argument("sleeve")
    a.add_argument("code", type=int)
    sub.add_parser("review")
    args = ap.parse_args(argv)
    try:
        cfg = config.load()
        m = Manager(cfg, datetime.now(IST).date())
        if args.cmd == "plan":
            p = m.plan(args.amount)
            text = report.monthly(p, cfg)
            (m.folder / f"report-{p['month']}.md").write_text(text, encoding="utf-8")
            print(text)
        elif args.cmd == "confirm":
            for r in m.confirm(args.month, args.on):
                print(f"Recorded {report.rupees(r['amount'])} in {r['name']}: {r['units']:.3f} units")
        elif args.cmd == "record":
            r = m.record(args.sleeve, args.code, args.type, args.amount, args.on, args.units)
            print(f"Recorded {r['type']} {report.rupees(r['amount'])} in {r['name']}: {r['units']:.3f} units")
        elif args.cmd == "choose":
            print(f"Future {args.sleeve} purchases will go to {m.set_choice(args.sleeve, args.code)}.")
        else:
            print(report.yearly(m.review(), cfg))
    except DataError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    return 0
