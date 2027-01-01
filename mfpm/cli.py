"""Commands:

    python -m mfpm plan [--amount 20000]                     what to buy this month
    python -m mfpm confirm 2027-01 --on 2027-01-05           record that month's plan as bought
    python -m mfpm record gold 119788 buy 5000 --on 2027-01-05 [--units 133.5]
    python -m mfpm choose midcap 147622                      use this fund for future purchases
    python -m mfpm review                                    half-yearly (Jan/Jul) check of every fund held
    python -m mfpm harvest                                   March ₹1.25L tax-free FIFO LTCG harvest plan
    python -m mfpm audit                                     AMC caps, style-overlap R² & tax structure audit
    python -m mfpm import-cas statement.pdf [--apply]           on your own computer only
    python -m mfpm dashboard                                 shareable page of what you own
    python -m mfpm backtest [--years 7]                      post-tax historical replay vs Nifty 50
"""

from __future__ import annotations

import argparse
import getpass
import sys
from datetime import date, datetime, timedelta, timezone

from . import config, dashboard, report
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
    sub.add_parser("harvest")
    sub.add_parser("audit")
    sub.add_parser("dashboard")
    a = sub.add_parser("import-cas")
    a.add_argument("pdf")
    a.add_argument("--password", help="leave out to be asked for it, so it is not saved in your command history")
    a.add_argument("--apply", action="store_true")
    a = sub.add_parser("backtest")
    a.add_argument("--years", type=int, default=7)
    a.add_argument("--no-harvest", action="store_true")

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
        elif args.cmd == "review":
            print(report.yearly(m.review(), cfg))
        elif args.cmd == "harvest":
            print(report.harvest_report(m.harvest()))
        elif args.cmd == "audit":
            print(report.audit_report(m.audit()))
        elif args.cmd == "dashboard":
            m.folder.mkdir(parents=True, exist_ok=True)
            f = m.folder / "dashboard.html"
            f.write_text(dashboard.page(dashboard.build(m)), encoding="utf-8")
            print(f"Wrote {f}")
        elif args.cmd == "import-cas":
            print(report.cas_report(m.import_cas(args.pdf, args.password if args.password is not None else getpass.getpass("Statement password: "), apply=args.apply)))
        elif args.cmd == "backtest":
            print(report.backtest_report(m.backtest(years=args.years, harvest=not args.no_harvest)))
    except DataError as e:
        print(f"Stopped: {e}", file=sys.stderr)
        return 1
    return 0
