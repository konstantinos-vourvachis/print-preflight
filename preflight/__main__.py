"""Command line: `python -m preflight serve | check FILE.pdf | samples`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .inspector import PreflightError, inspect_pdf

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="preflight")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the web app")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=5000)
    c = sub.add_parser("check", help="inspect a PDF and print the findings")
    c.add_argument("pdf")
    c.add_argument("--json", action="store_true")
    sub.add_parser("samples", help="(re)generate the sample PDFs into ./samples")
    args = ap.parse_args(argv)

    if args.cmd == "serve":
        from .web import create_app
        create_app().run(host=args.host, port=args.port)
        return 0
    if args.cmd == "samples":
        from .samples import generate_all
        for name, p in generate_all(ROOT / "samples").items():
            print(f"wrote {p.relative_to(ROOT)}")
        return 0

    path = Path(args.pdf)
    try:
        report = inspect_pdf(path.read_bytes(), path.name)
    except (PreflightError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report.to_dict(), indent=2))
    else:
        print(f"{report.filename}: {report.verdict.upper().replace('_', ' ')}  {report.counts()}")
        for f in report.findings:
            print(f"  [{f.status:<12}] p{f.page} {f.title}\n      measured: {f.measured}\n      expected: {f.expected}\n      fix: {f.fix}")
    return {"pass": 0, "needs_review": 1, "fail": 1}[report.verdict]


if __name__ == "__main__":
    raise SystemExit(main())
