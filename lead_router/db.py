"""SQLite helpers: open the database, apply schema.sql, load the Clay export into accounts."""
import csv
import sqlite3
from pathlib import Path

from .config import DATA, ROOT
from .domains import normalize_domain, website_mismatch

DEFAULT_DB = ROOT / "lead_router.db"  # *.db is gitignored


def connect(path=DEFAULT_DB):
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)  # e.g. data/demo/ on a fresh checkout
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    return conn


def _to_int(value):
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def load_accounts(conn, csv_path=None):
    """Upsert every row of the Clay export. Safe to run repeatedly. Returns rows loaded."""
    count = 0
    with open(csv_path or DATA / "clay_export.csv", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            domain = normalize_domain(row.get("domain"))
            if not domain:
                continue
            conn.execute(
                """
                INSERT INTO accounts (domain, company_name, website, employee_count, industry, country, needs_review)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(domain) DO UPDATE SET
                  company_name   = excluded.company_name,
                  website        = excluded.website,
                  employee_count = excluded.employee_count,
                  industry       = excluded.industry,
                  country        = excluded.country,
                  needs_review   = excluded.needs_review
                """,
                (domain, row.get("Name") or domain, row.get("Website"), _to_int(row.get("Employee Count")),
                 row.get("Industry"), row.get("Country"), website_mismatch(domain, row.get("Website"))),
            )
            count += 1
    conn.commit()
    return count


def get_account(conn, domain):
    return conn.execute("SELECT * FROM accounts WHERE domain = ?", (domain,)).fetchone()


def assigned_counts(conn):
    """{rep name: number of leads assigned}. This is what round-robin reads."""
    rows = conn.execute(
        "SELECT owner, COUNT(*) AS n FROM leads WHERE owner IS NOT NULL GROUP BY owner"
    ).fetchall()
    return {r["owner"]: r["n"] for r in rows}
