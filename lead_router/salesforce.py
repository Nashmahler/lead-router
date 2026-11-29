"""Push scored and routed leads to Salesforce as upserts by external ID (Event_Id__c).

Nothing here decides a score or an owner: it only copies what SQLite already holds.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

from .config import ROOT

REQUIRED_ENV = ("SALESFORCE_INSTANCE_URL", "SALESFORCE_CLIENT_ID", "SALESFORCE_CLIENT_SECRET")

# Reps are fictional, so they are not Salesforce users. OwnerId stays with the Run As user,
# and the routing result is recorded in Routed_Team__c / Routed_Rep__c.
EXTERNAL_ID_FIELD = "Event_Id__c"


def build_payload(lead, account):
    """Build the Salesforce Lead body for one lead row and its account row.

    No real person's name, email or phone is sent. LastName is a placeholder built from the
    event id (Salesforce requires one) and the external ID itself goes in the URL, not the body.
    """
    reasons = json.loads(lead["score_reasons"]) if lead["score_reasons"] else []
    return {
        "LastName": f"Requester {lead['event_id']}",
        "Company": account["company_name"],
        "Title": lead["requester_role"],
        "LeadSource": "Web",
        "NumberOfEmployees": account["employee_count"],
        "Website": lead["domain"],
        "Description": lead["message"],
        "Lead_Score__c": lead["score"],
        "Score_Reasons__c": "\n".join(reasons),
        "Lead_Band__c": lead["band"],
        "Routed_Team__c": lead["team"],
        "Routed_Rep__c": lead["owner"],
        "Routed_At__c": lead["routed_at"],
        "Needs_Review__c": account["needs_review"],
    }


def unsynced_leads(conn):
    """Leads not yet pushed, oldest request first. Returns [(lead_row, account_row), ...].

    salesforce_id IS NULL only saves calls. The external ID is what prevents duplicates.
    """
    leads = conn.execute(
        "SELECT * FROM leads WHERE salesforce_id IS NULL ORDER BY requested_at, id"
    ).fetchall()
    out = []
    for lead in leads:
        account = conn.execute("SELECT * FROM accounts WHERE domain = ?", (lead["domain"],)).fetchone()
        out.append((lead, account))
    return out


def load_env_file(path=None):
    """Read KEY=VALUE lines from .env into os.environ. Real environment variables win. Values are never printed."""
    path = path or ROOT / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip("'\"")
        if value:
            os.environ.setdefault(key.strip(), value)


def credentials_from_env(env=None):
    """Returns the three Salesforce settings, or None if any is missing (which means: dry run)."""
    env = os.environ if env is None else env
    values = {name: (env.get(name) or "").strip() for name in REQUIRED_ENV}
    return values if all(values.values()) else None


def upsert_path(event_id):
    return f"sobjects/Lead/{EXTERNAL_ID_FIELD}/{event_id}"


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(conn, step, status, detail, clock=_utc_now):
    conn.execute(
        "INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, ?, ?)",
        (clock(), step, status, detail),
    )


def sync(conn, client=None, out=print, clock=_utc_now):
    """Push unsynced leads. With no client this is a dry run: print each payload, send nothing."""
    leads = unsynced_leads(conn)
    if client is None:
        for lead, account in leads:
            out(f"DRY RUN  PATCH {upsert_path(lead['event_id'])}")
            out(json.dumps(build_payload(lead, account), indent=2, ensure_ascii=False))
        with conn:
            _log(conn, "salesforce_sync", "ok", f"dry run: {len(leads)} payloads printed, nothing sent", clock)
        return {"mode": "dry_run", "payloads": len(leads), "created": 0, "updated": 0, "failed": 0}
    raise NotImplementedError("live sync is added in the next step")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Push scored and routed leads to Salesforce (upsert by external ID).")
    parser.add_argument("--db", default=None)
    parser.add_argument("--dry-run", action="store_true", help="print payloads and send nothing, even if credentials are set")
    args = parser.parse_args(argv)

    from .db import DEFAULT_DB, connect

    load_env_file()
    creds = credentials_from_env()
    conn = connect(args.db or DEFAULT_DB)
    if args.dry_run or creds is None:
        reason = "--dry-run given" if args.dry_run else "Salesforce credentials not set"
        print(f"Dry run ({reason}): nothing will be sent.", file=sys.stderr)
        result = sync(conn)
    else:
        raise NotImplementedError("live sync is added in the next step")
    print(f"mode={result['mode']} payloads={result['payloads']}", file=sys.stderr)


if __name__ == "__main__":
    main()
