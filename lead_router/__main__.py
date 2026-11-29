"""python -m lead_router [--db PATH] [--events DIR]"""
import argparse

from .db import DEFAULT_DB, connect, load_accounts
from .pipeline import run


def main():
    parser = argparse.ArgumentParser(description="Score and route demo requests (no outside services).")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--events", default=None, help="folder of event JSON files")
    args = parser.parse_args()

    conn = connect(args.db)
    load_accounts(conn)
    result = run(conn, args.events)
    for line in result["lines"]:
        print(line)
    print(f"new={result['new']} already_processed={result['already_processed']} failed={result['failed']}")


if __name__ == "__main__":
    main()
