"""Terminal entry point for a shopping conversation or JSON Lines evidence."""

import argparse
import json
import sqlite3
from pathlib import Path
import sys

from .advisor import Advisor, WELCOME
from .storage import DEFAULT_DB, Store


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--session", default="terminal")
    parser.add_argument("--jsonl", action="store_true", help="Read one turn per line and print its JSON trace.")
    args = parser.parse_args()
    try:
        app = Advisor(Store(args.db))
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"Could not start shopping advisor ({type(exc).__name__}).", file=sys.stderr)
        return 1
    if args.jsonl:
        for line in sys.stdin:
            message = line.rstrip("\r\n")
            print(json.dumps(app.turn(args.session, message).record(message), ensure_ascii=False))
        return 0

    print(f"Shopping Advisor | {WELCOME}\nUse Ctrl+D (or Ctrl+Z then Enter on Windows) to exit.")
    while True:
        try:
            message = input("\nYou > ")
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        print(app.turn(args.session, message).message)


if __name__ == "__main__":
    raise SystemExit(main())
