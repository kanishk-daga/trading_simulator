"""
Review and, only with --apply, clear option expiries that an earlier loader
invented for positions saved before expiry was recorded.

    python remediate_expiry.py                 # list what would change
    python remediate_expiry.py --db COPY.db    # same, against a copy
    python remediate_expiry.py --apply         # back up, then set them to NULL

Prices, P&L and cash are never changed. Stop the app before using --apply.
"""

import argparse
import sys

import database as db


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", default=db.DB_PATH, help="database file (default: the live one)")
    parser.add_argument("--apply", action="store_true", help="make the change")
    args = parser.parse_args()
    db.DB_PATH = args.db

    try:
        result = db.clear_fabricated_expiry(apply=args.apply)
    except db.StorageError as e:
        print(f"Nothing changed: {e}", file=sys.stderr)
        return 1

    print(f"Database: {args.db}")
    for change in result["changes"]:
        print(f"  {change['table']}: {change['uid']}  expiry {change['expiry']} -> NULL")
    if not result["changes"]:
        print("  No invented expiries found.")
    elif result["applied"]:
        print(f"Applied. Backup: {result['backup']}")
    else:
        print("Dry run: nothing was changed. Re-run with --apply after review.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
