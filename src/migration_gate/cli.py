from __future__ import annotations
import argparse, sys
from . import __version__
from .core import SEVERITIES, analyze_paths, render

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="migration-gate",
        description="Will this database migration break old code, lock production, or trap you without rollback? Deterministic, offline, never executes SQL.")
    p.add_argument("--version", action="version", version=f"migration-gate {__version__}")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="scan .sql migration files or a directory")
    s.add_argument("paths", nargs="+")
    s.add_argument("--format", choices=["table", "json", "markdown", "html"], default="table")
    s.add_argument("--fail-on", choices=SEVERITIES, default="high")
    s.add_argument("--min-score", type=int, default=0)
    s.add_argument("--require-rollback", action="store_true", help="require a .down.sql / rollback/ partner per migration")
    args = p.parse_args(argv)
    if args.cmd != "scan":
        p.print_help(); return 2
    try:
        rep = analyze_paths(args.paths, require_rollback=args.require_rollback)
    except (FileNotFoundError, OSError) as e:
        print(f"error: {e}", file=sys.stderr); return 2
    print(render(rep, args.format))
    threshold = SEVERITIES.index(args.fail_on)
    if rep.score < args.min_score:
        return 1
    return 1 if any(SEVERITIES.index(f.severity) >= threshold for f in rep.findings) else 0

if __name__ == "__main__":
    raise SystemExit(main())
