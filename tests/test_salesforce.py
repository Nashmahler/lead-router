import json
import socket

import pytest

from lead_router.config import DATA
from lead_router.db import connect, load_accounts
from lead_router.pipeline import run
from lead_router.salesforce import build_payload, unsynced_leads

CLOCK = lambda: "2026-11-30T20:00:00+00:00"  # noqa: E731


@pytest.fixture
def conn():
    c = connect(":memory:")
    load_accounts(c)
    run(c, DATA / "sample_events", clock=CLOCK)
    return c


def payloads(conn):
    return {lead["event_id"]: build_payload(lead, acct) for lead, acct in unsynced_leads(conn)}


# --- the safety net itself ---
def test_network_is_blocked_in_tests():
    with pytest.raises(RuntimeError, match="Network access is blocked"):
        socket.create_connection(("login.salesforce.com", 443))


def test_salesforce_env_vars_are_cleared_in_tests():
    import os
    assert not any(k.startswith("SALESFORCE_") for k in os.environ)


# --- payloads ---
def test_six_unsynced_leads_oldest_first(conn):
    assert [l["event_id"] for l, _ in unsynced_leads(conn)] == [
        "evt_2001", "evt_2002", "evt_2003", "evt_2004", "evt_2007", "evt_2008"]


def test_payload_for_a_hot_lead(conn):
    p = payloads(conn)["evt_2007"]
    assert p["LastName"] == "Requester evt_2007"
    assert p["Company"] == "Retool" and p["Website"] == "retool.com"
    assert p["Title"] == "Business Operations Manager" and p["LeadSource"] == "Web"
    assert p["NumberOfEmployees"] == 401
    assert p["Lead_Score__c"] == 85 and p["Lead_Band__c"] == "hot"
    assert (p["Routed_Team__c"], p["Routed_Rep__c"]) == ("NA-Mid-Market", "Riley Park")
    assert p["Routed_At__c"] == "2026-11-30T20:00:00+00:00"
    assert p["Score_Reasons__c"].splitlines()[0] == "+35 employee count in our sweet spot (100-2,000)"
    assert len(p["Score_Reasons__c"].splitlines()) == 4


def test_nurture_lead_has_team_but_no_rep(conn):
    p = payloads(conn)["evt_2002"]
    assert (p["Lead_Band__c"], p["Routed_Team__c"], p["Routed_Rep__c"]) == ("nurture", "Nurture", None)


def test_needs_review_is_carried_for_flagged_accounts_only(conn):
    ps = payloads(conn)
    assert ps["evt_2002"]["Needs_Review__c"] == "Clay website figma.bot doesn't match figma.com"
    assert "notion.com" in ps["evt_2001"]["Needs_Review__c"]
    assert ps["evt_2007"]["Needs_Review__c"] is None


def test_external_id_is_not_in_the_body(conn):
    # It goes in the URL of the upsert; sending it in the body too is an error for PATCH upserts.
    assert all("Event_Id__c" not in p for p in payloads(conn).values())


def test_no_personal_data_in_any_payload(conn):
    text = json.dumps(payloads(conn))
    assert "@" not in text and "requester1" not in text
    assert not any(k in {"Email", "Phone", "FirstName"} for p in payloads(conn).values() for k in p)


# --- dry run ---
from lead_router.salesforce import credentials_from_env, load_env_file, sync, upsert_path  # noqa: E402


def test_dry_run_prints_every_payload_and_sends_nothing(conn):
    lines = []
    result = sync(conn, client=None, out=lines.append)  # network is blocked, so any send would raise
    assert result["mode"] == "dry_run" and result["payloads"] == 6
    text = "\n".join(lines)
    assert "DRY RUN  PATCH sobjects/Lead/Event_Id__c/evt_2001" in text
    assert '"LastName": "Requester evt_2007"' in text


def test_dry_run_leaves_leads_unsynced_and_logs_one_row(conn):
    sync(conn, out=lambda s: None)
    sync(conn, out=lambda s: None)
    assert conn.execute("SELECT COUNT(*) FROM leads WHERE salesforce_id IS NOT NULL").fetchone()[0] == 0
    rows = conn.execute("SELECT status, detail FROM runs_log WHERE step='salesforce_sync'").fetchall()
    assert [tuple(r) for r in rows] == [("ok", "dry run: 6 payloads printed, nothing sent")] * 2


def test_upsert_path_puts_external_id_in_the_url():
    assert upsert_path("evt_2001") == "sobjects/Lead/Event_Id__c/evt_2001"


def test_credentials_must_all_be_present():
    assert credentials_from_env({}) is None
    assert credentials_from_env({"SALESFORCE_INSTANCE_URL": "https://x.my.salesforce.com",
                                 "SALESFORCE_CLIENT_ID": "id"}) is None
    full = {"SALESFORCE_INSTANCE_URL": "https://x.my.salesforce.com",
            "SALESFORCE_CLIENT_ID": "id", "SALESFORCE_CLIENT_SECRET": "s"}
    assert credentials_from_env(full) == full
    assert credentials_from_env({**full, "SALESFORCE_CLIENT_ID": "  "}) is None


def test_env_file_fills_gaps_but_never_overrides(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nSALESFORCE_CLIENT_ID='from-file'\nSALESFORCE_CLIENT_SECRET=\nOTHER=1\n")
    monkeypatch.setenv("SALESFORCE_INSTANCE_URL", "https://real.example")
    monkeypatch.setenv("SALESFORCE_CLIENT_ID", "from-real-env")
    load_env_file(env)
    import os
    assert os.environ["SALESFORCE_CLIENT_ID"] == "from-real-env"
    assert "SALESFORCE_CLIENT_SECRET" not in os.environ  # empty values are ignored
    monkeypatch.delenv("OTHER", raising=False)


def test_missing_env_file_is_fine(tmp_path):
    load_env_file(tmp_path / "nope.env")


def test_cli_without_credentials_is_a_dry_run(tmp_path, capsys, monkeypatch):
    from lead_router import salesforce
    from lead_router.db import connect
    db = tmp_path / "t.db"
    c = connect(db)
    load_accounts(c)
    run(c, DATA / "sample_events", clock=CLOCK)
    c.close()
    monkeypatch.setattr(salesforce, "load_env_file", lambda *a, **k: None)  # don't read a real .env
    salesforce.main(["--db", str(db)])
    captured = capsys.readouterr()
    assert "Dry run (Salesforce credentials not set)" in captured.err
    assert captured.out.count("DRY RUN  PATCH") == 6
