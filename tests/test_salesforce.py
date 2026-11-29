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


# --- the live client, with a fake HTTP session (never the real network) ---
from lead_router.salesforce import (  # noqa: E402
    SalesforceClient, SalesforceError, custom_field_names, run_check)

INSTANCE = "https://example-dev-ed.my.salesforce.com"
SECRET = "super-secret-value"


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body

    def json(self):
        if self._body is None:
            raise ValueError("no body")
        return self._body


class FakeSession:
    """Plays back scripted responses. `rules` maps (method, url suffix) -> response or list of responses."""

    def __init__(self, rules):
        self.rules, self.calls = rules, []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        for (m, suffix), resp in self.rules.items():
            if m == method and url.endswith(suffix):
                if isinstance(resp, list):
                    return resp.pop(0) if len(resp) > 1 else resp[0]
                return resp
        raise AssertionError(f"unexpected call: {method} {url}")


TOKEN_OK = {("POST", "/services/oauth2/token"): FakeResponse(200, {"access_token": "tok-123"})}


def make(rules):
    session = FakeSession({**TOKEN_OK, **rules})
    return SalesforceClient(INSTANCE, "client-id", SECRET, api_version="v66.0", session=session), session


def lead_path(event_id):
    return f"/services/data/v66.0/sobjects/Lead/Event_Id__c/{event_id}"


def test_token_uses_client_credentials_with_basic_auth_and_is_cached():
    client, session = make({("PATCH", lead_path("evt_1")): FakeResponse(201, {"id": "00Q1", "success": True})})
    client.upsert_lead("evt_1", {"LastName": "x"})
    client.upsert_lead("evt_1", {"LastName": "x"})
    token_calls = [c for c in session.calls if c[1].endswith("/oauth2/token")]
    assert len(token_calls) == 1  # cached
    method, url, kw = token_calls[0]
    assert url == f"{INSTANCE}/services/oauth2/token"
    assert kw["data"] == {"grant_type": "client_credentials"} and kw["auth"] == ("client-id", SECRET)
    assert SECRET not in url  # secret is never in a URL


def test_upsert_is_a_patch_to_the_external_id_url_with_bearer_token():
    client, session = make({("PATCH", lead_path("evt_2001")): FakeResponse(201, {"id": "00Q1", "success": True})})
    assert client.upsert_lead("evt_2001", {"LastName": "Requester evt_2001"}) == ("created", "00Q1")
    method, url, kw = session.calls[-1]
    assert (method, url) == ("PATCH", INSTANCE + lead_path("evt_2001"))
    assert kw["headers"]["Authorization"] == "Bearer tok-123"
    assert kw["json"] == {"LastName": "Requester evt_2001"}


def test_update_200_is_also_an_update():
    client, _ = make({
        ("PATCH", lead_path("evt_1")): FakeResponse(200),
        ("GET", lead_path("evt_1")): FakeResponse(200, {"Id": "00Q9"}),
    })
    assert client.upsert_lead("evt_1", {}) == ("updated", "00Q9")


def test_update_204_looks_up_the_id():
    client, session = make({
        ("PATCH", lead_path("evt_1")): FakeResponse(204),
        ("GET", lead_path("evt_1")): FakeResponse(200, {"Id": "00Q9"}),
    })
    assert client.upsert_lead("evt_1", {}) == ("updated", "00Q9")
    assert session.calls[-1][2]["params"] == {"fields": "Id"}


def test_external_id_is_url_encoded():
    client, session = make({("PATCH", lead_path("a%2Fb")): FakeResponse(201, {"id": "1"})})
    client.upsert_lead("a/b", {})
    assert session.calls[-1][1].endswith("/Event_Id__c/a%2Fb")


def test_expired_token_is_refreshed_once():
    client, session = make({
        ("PATCH", lead_path("evt_1")): [FakeResponse(401, [{"errorCode": "INVALID_SESSION_ID", "message": "x"}]),
                                         FakeResponse(201, {"id": "00Q1"})],
    })
    assert client.upsert_lead("evt_1", {}) == ("created", "00Q1")
    assert len([c for c in session.calls if c[1].endswith("/oauth2/token")]) == 2


def test_error_response_raises_with_salesforce_error_code_but_no_payload_or_secret():
    client, _ = make({("PATCH", lead_path("evt_1")): FakeResponse(
        400, [{"errorCode": "REQUIRED_FIELD_MISSING", "message": "Required fields are missing: [Company]"}])})
    with pytest.raises(SalesforceError) as err:
        client.upsert_lead("evt_1", {"Description": "private text"})
    text = str(err.value)
    assert "REQUIRED_FIELD_MISSING" in text and "400" in text
    assert "private text" not in text and SECRET not in text and "tok-123" not in text


def test_token_failure_message_has_salesforce_reason_but_no_secret():
    session = FakeSession({("POST", "/services/oauth2/token"): FakeResponse(
        400, {"error": "unsupported_grant_type", "error_description": "grant type not supported"})})
    client = SalesforceClient(INSTANCE, "client-id", SECRET, session=session)
    with pytest.raises(SalesforceError) as err:
        client.get_token()
    assert "unsupported_grant_type" in str(err.value) and SECRET not in str(err.value)


def test_network_error_becomes_a_safe_salesforce_error():
    import requests

    class Boom:
        def request(self, *a, **k):
            raise requests.ConnectionError(f"could not reach {INSTANCE} with {SECRET}")

    with pytest.raises(SalesforceError) as err:
        SalesforceClient(INSTANCE, "client-id", SECRET, session=Boom()).get_token()
    assert str(err.value) == "network error: ConnectionError" and SECRET not in str(err.value)


@pytest.mark.parametrize("url", ["http://x.my.salesforce.com", "https://login.salesforce.com",
                                 "https://test.salesforce.com", "x.my.salesforce.com", ""])
def test_bad_instance_urls_are_refused(url):
    with pytest.raises(ValueError):
        SalesforceClient(url, "id", SECRET)


# --- live sync ---
def test_live_sync_upserts_every_lead_and_saves_ids(conn):
    rules = {("PATCH", lead_path(e)): FakeResponse(201, {"id": f"00Q-{e}"})
             for e in ["evt_2001", "evt_2002", "evt_2003", "evt_2004", "evt_2007", "evt_2008"]}
    client, session = make(rules)
    result = sync(conn, client, out=lambda s: None)
    assert (result["created"], result["updated"], result["failed"]) == (6, 0, 0)
    ids = dict(conn.execute("SELECT event_id, salesforce_id FROM leads").fetchall())
    assert ids["evt_2007"] == "00Q-evt_2007" and None not in ids.values()
    assert all(c[0] == "PATCH" for c in session.calls if "/sobjects/" in c[1])  # upserts only, never a POST create


def test_second_live_run_sends_nothing(conn):
    rules = {("PATCH", lead_path(e)): FakeResponse(201, {"id": f"00Q-{e}"})
             for e in ["evt_2001", "evt_2002", "evt_2003", "evt_2004", "evt_2007", "evt_2008"]}
    client, session = make(rules)
    sync(conn, client, out=lambda s: None)
    calls_after_first = len(session.calls)
    result = sync(conn, client, out=lambda s: None)
    assert result["payloads"] == 0 and len(session.calls) == calls_after_first


def test_lost_database_rerun_hits_the_same_urls_so_salesforce_cannot_duplicate(conn):
    rules = {("PATCH", lead_path(e)): FakeResponse(201, {"id": f"00Q-{e}"})
             for e in ["evt_2001", "evt_2002", "evt_2003", "evt_2004", "evt_2007", "evt_2008"]}
    client, session = make(rules)
    sync(conn, client, out=lambda s: None)
    first_urls = [c[1] for c in session.calls if c[0] == "PATCH"]
    conn.execute("UPDATE leads SET salesforce_id = NULL")  # pretend the local record of ids was lost
    for key in list(rules):  # Salesforce now says "updated" (204) for every existing lead
        session.rules[key] = FakeResponse(204)
        session.rules[("GET", key[1])] = FakeResponse(200, {"Id": "00Q-same"})
    result = sync(conn, client, out=lambda s: None)
    assert result["updated"] == 6 and result["created"] == 0
    assert [c[1] for c in session.calls if c[0] == "PATCH"][6:] == first_urls  # same external-ID URLs


# --- --check ---
def describe_body(missing=(), ext_ok=True):
    names = [n for n in custom_field_names() if n not in missing]
    return {"fields": [{"name": n, "externalId": ext_ok, "unique": ext_ok} for n in names]}


def check_rules(describe, versions=("65.0", "66.0")):
    return {
        ("GET", "/services/data/"): FakeResponse(200, [{"version": v} for v in versions]),
        ("GET", "/services/data/v66.0/sobjects/Lead/describe"): FakeResponse(200, describe),
    }


def run_check_with(rules):
    lines = []
    session = FakeSession({**TOKEN_OK, **rules})
    code = run_check({"SALESFORCE_INSTANCE_URL": INSTANCE, "SALESFORCE_CLIENT_ID": "client-id",
                      "SALESFORCE_CLIENT_SECRET": SECRET}, session=session, out=lines.append)
    return code, "\n".join(lines)


def test_check_passes_when_everything_is_set_up():
    code, text = run_check_with(check_rules(describe_body()))
    assert code == 0 and "FAIL" not in text
    assert SECRET not in text and "tok-123" not in text


def test_check_names_the_missing_fields():
    code, text = run_check_with(check_rules(describe_body(missing=["Routed_Rep__c", "Needs_Review__c"])))
    assert code == 1 and "Needs_Review__c, Routed_Rep__c" in text


def test_check_flags_external_id_not_unique():
    code, text = run_check_with(check_rules(describe_body(ext_ok=False)))
    assert code == 1 and "External ID and Unique" in text


def test_check_flags_unavailable_api_version():
    code, text = run_check_with(check_rules(describe_body(), versions=("62.0", "63.0")))
    assert code == 1 and "SALESFORCE_API_VERSION=v63.0" in text


def test_check_reports_token_failure_without_secret():
    session = FakeSession({("POST", "/services/oauth2/token"): FakeResponse(
        400, {"error": "invalid_client", "error_description": "invalid client credentials"})})
    lines = []
    code = run_check({"SALESFORCE_INSTANCE_URL": INSTANCE, "SALESFORCE_CLIENT_ID": "client-id",
                      "SALESFORCE_CLIENT_SECRET": SECRET}, session=session, out=lines.append)
    assert code == 1 and "invalid_client" in lines[0] and SECRET not in lines[0]


# --- failures: logged once, alerted once, never stop the batch ---
from lead_router import alerts  # noqa: E402

ALL = ["evt_2001", "evt_2002", "evt_2003", "evt_2004", "evt_2007", "evt_2008"]


def ok_rules():
    return {("PATCH", lead_path(e)): FakeResponse(201, {"id": f"00Q-{e}"}) for e in ALL}


class Alerts:
    def __init__(self, deliver=True):
        self.messages, self.deliver = [], deliver

    def __call__(self, message):
        self.messages.append(message)
        return self.deliver


BAD = FakeResponse(400, [{"errorCode": "REQUIRED_FIELD_MISSING", "message": "Required fields are missing: [Company]"}])


def failed_rows(conn):
    return [tuple(r) for r in conn.execute(
        "SELECT step, detail, alerted FROM runs_log WHERE status='failed' AND step LIKE 'salesforce%' ORDER BY id")]


def test_one_bad_lead_is_logged_and_alerted_and_the_rest_still_sync(conn):
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    client, _ = make(rules)
    alert = Alerts()
    result = sync(conn, client, out=lambda s: None, alert=alert)
    assert (result["created"], result["failed"]) == (5, 1)
    assert conn.execute("SELECT salesforce_id FROM leads WHERE event_id='evt_2003'").fetchone()[0] is None
    assert conn.execute("SELECT COUNT(*) FROM leads WHERE salesforce_id IS NOT NULL").fetchone()[0] == 5
    [(step, detail, alerted)] = failed_rows(conn)
    assert step == "salesforce:evt_2003" and "REQUIRED_FIELD_MISSING" in detail and alerted == 1
    assert len(alert.messages) == 1 and "evt_2003" in alert.messages[0]


def test_same_failure_on_a_rerun_is_not_logged_or_alerted_again(conn):
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    client, session = make(rules)
    alert = Alerts()
    sync(conn, client, out=lambda s: None, alert=alert)
    sync(conn, client, out=lambda s: None, alert=alert)
    assert len(failed_rows(conn)) == 1 and len(alert.messages) == 1
    # but the lead WAS retried on the second run
    assert len([c for c in session.calls if c[1].endswith(lead_path("evt_2003"))]) == 2


def test_failed_lead_syncs_on_a_later_run_once_fixed(conn):
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    client, session = make(rules)
    sync(conn, client, out=lambda s: None, alert=Alerts())
    session.rules[("PATCH", lead_path("evt_2003"))] = FakeResponse(201, {"id": "00Q-fixed"})
    result = sync(conn, client, out=lambda s: None, alert=Alerts())
    assert result["created"] == 1
    assert conn.execute("SELECT salesforce_id FROM leads WHERE event_id='evt_2003'").fetchone()[0] == "00Q-fixed"


def test_token_failure_aborts_with_one_row_and_one_alert_and_sends_no_leads(conn):
    session = FakeSession({("POST", "/services/oauth2/token"): FakeResponse(
        400, {"error": "invalid_client", "error_description": "invalid client credentials"})})
    client = SalesforceClient(INSTANCE, "client-id", SECRET, api_version="v66.0", session=session)
    alert = Alerts()
    result = sync(conn, client, out=lambda s: None, alert=alert)
    assert result["aborted"] and result["failed"] == 6
    assert len(failed_rows(conn)) == 1 and failed_rows(conn)[0][0] == "salesforce_sync"
    assert len(alert.messages) == 1 and SECRET not in alert.messages[0]
    assert all("/sobjects/" not in c[1] for c in session.calls)
    sync(conn, client, out=lambda s: None, alert=alert)  # re-run: still failing, but silent
    assert len(failed_rows(conn)) == 1 and len(alert.messages) == 1


def test_undelivered_alert_is_retried_not_duplicated(conn):
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    client, _ = make(rules)
    down = Alerts(deliver=False)
    sync(conn, client, out=lambda s: None, alert=down)
    assert failed_rows(conn)[0][2] == 0  # not marked alerted: nobody saw it
    up = Alerts(deliver=True)
    sync(conn, client, out=lambda s: None, alert=up)
    assert len(failed_rows(conn)) == 1 and failed_rows(conn)[0][2] == 1 and len(up.messages) == 1


def test_unexpected_exception_logs_type_only_not_text_or_payload(conn):
    class Weird(FakeSession):
        def request(self, method, url, **kw):
            if method == "PATCH":
                raise KeyError(f"leaked {SECRET} and {kw['json']['Description']}")
            return super().request(method, url, **kw)

    session = Weird(dict(TOKEN_OK))
    client = SalesforceClient(INSTANCE, "client-id", SECRET, api_version="v66.0", session=session)
    alert = Alerts()
    sync(conn, client, out=lambda s: None, alert=alert)
    details = " ".join(r[1] for r in failed_rows(conn))
    assert "unexpected error: KeyError" in details
    assert SECRET not in details and "Looking to automate" not in details
    assert all(SECRET not in m for m in alert.messages)


def test_summary_row_counts_failures(conn):
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    client, _ = make(rules)
    sync(conn, client, out=lambda s: None, alert=Alerts())
    detail = conn.execute("SELECT detail FROM runs_log WHERE step='salesforce_sync'").fetchone()[0]
    assert detail == "live: created=5 updated=0 failed=1"


def test_alert_goes_to_stderr_with_a_prefix(capsys):
    assert alerts.send_alert("something broke") is True
    assert capsys.readouterr().err == "ALERT: something broke\n"


def test_cli_live_run_exits_nonzero_on_failure_and_alerts_on_stderr(tmp_path, capsys, monkeypatch):
    from lead_router import salesforce
    from lead_router.db import connect
    db = tmp_path / "t.db"
    c = connect(db)
    load_accounts(c)
    run(c, DATA / "sample_events", clock=CLOCK)
    c.close()
    rules = ok_rules()
    rules[("PATCH", lead_path("evt_2003"))] = BAD
    fake_client, _ = make(rules)
    monkeypatch.setattr(salesforce, "load_env_file", lambda *a, **k: None)
    monkeypatch.setattr(salesforce, "make_client", lambda creds, session=None: fake_client)
    monkeypatch.setenv("SALESFORCE_INSTANCE_URL", INSTANCE)
    monkeypatch.setenv("SALESFORCE_CLIENT_ID", "client-id")
    monkeypatch.setenv("SALESFORCE_CLIENT_SECRET", SECRET)
    assert salesforce.main(["--db", str(db)]) == 1
    err = capsys.readouterr().err
    assert "ALERT: Salesforce sync failed (salesforce:evt_2003)" in err and SECRET not in err
    assert "created=5" in err and "failed=1" in err
