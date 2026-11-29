import json

import pytest

from lead_router.config import DATA
from lead_router.db import connect, load_accounts
from lead_router.pipeline import run

SAMPLES = DATA / "sample_events"
CLOCK = lambda: "2026-11-30T20:00:00+00:00"  # noqa: E731


@pytest.fixture
def conn():
    c = connect(":memory:")
    load_accounts(c)
    return c


def lead_rows(conn):
    return [tuple(r) for r in conn.execute("SELECT * FROM leads ORDER BY id")]


def write_event(folder, event_id, domain, role="VP Finance", requested_at="2026-11-30T10:00:00Z"):
    company = {"domain": domain} if domain is not None else {}
    (folder / f"{event_id}.json").write_text(json.dumps({
        "event": "demo.requested", "id": event_id, "requested_at": requested_at,
        "requester": {"role": role, "email": "x@example.com"}, "company": company, "message": "hi"}))


def test_sample_events_end_to_end(conn):
    result = run(conn, SAMPLES, clock=CLOCK)
    assert (result["new"], result["already_processed"], result["failed"]) == (6, 0, 2)
    got = {r["event_id"]: (r["domain"], r["score"], r["band"], r["team"], r["owner"])
           for r in conn.execute("SELECT * FROM leads")}
    assert got == {
        "evt_2001": ("notion.so", 70, "warm", "NA-Enterprise", "Morgan Reyes"),
        "evt_2002": ("figma.com", 45, "nurture", "Nurture", None),
        "evt_2003": ("personio.com", 70, "warm", "EMEA-Enterprise", "Theo Martin"),
        "evt_2004": ("linear.app", 70, "warm", "NA-Mid-Market", "Casey Nguyen"),
        "evt_2007": ("retool.com", 85, "hot", "NA-Mid-Market", "Riley Park"),
        "evt_2008": ("brex.com", 85, "hot", "NA-Mid-Market", "Casey Nguyen"),
    }


def test_reasons_are_saved_as_json(conn):
    run(conn, SAMPLES, clock=CLOCK)
    reasons = json.loads(conn.execute("SELECT score_reasons FROM leads WHERE event_id='evt_2007'").fetchone()[0])
    assert reasons[0] == "+35 employee count in our sweet spot (100-2,000)" and len(reasons) == 4


def test_figma_event_with_messy_url_joins_and_is_flagged(conn):
    run(conn, SAMPLES, clock=CLOCK)
    lead = conn.execute("""SELECT l.domain, a.needs_review FROM leads l JOIN accounts a USING(domain)
                           WHERE event_id='evt_2002'""").fetchone()
    assert lead["domain"] == "figma.com" and "figma.bot" in lead["needs_review"]
    # flagged, not blocked: the lead was still scored and saved
    assert conn.execute("SELECT score FROM leads WHERE event_id='evt_2002'").fetchone()[0] == 45


def test_rerun_changes_nothing(conn):
    run(conn, SAMPLES, clock=CLOCK)
    leads_before = lead_rows(conn)
    accounts_before = [tuple(r) for r in conn.execute("SELECT * FROM accounts ORDER BY domain")]
    failed_before = conn.execute("SELECT COUNT(*) FROM runs_log WHERE status='failed'").fetchone()[0]

    result = run(conn, SAMPLES, clock=lambda: "2026-12-01T09:00:00+00:00")
    assert (result["new"], result["already_processed"], result["failed"]) == (0, 6, 2)
    assert lead_rows(conn) == leads_before  # same rows, same owners, same routed_at
    assert [tuple(r) for r in conn.execute("SELECT * FROM accounts ORDER BY domain")] == accounts_before
    # no repeated failure rows (so a later alert fires once); just one new summary row
    assert conn.execute("SELECT COUNT(*) FROM runs_log WHERE status='failed'").fetchone()[0] == failed_before
    assert conn.execute("SELECT COUNT(*) FROM runs_log WHERE step='run_summary'").fetchone()[0] == 2


def test_summary_row_per_run_has_counts(conn):
    run(conn, SAMPLES, clock=CLOCK)
    run(conn, SAMPLES, clock=CLOCK)
    details = [r[0] for r in conn.execute("SELECT detail FROM runs_log WHERE step='run_summary' ORDER BY id")]
    assert details == ["new=6 already_processed=0 failed=2", "new=0 already_processed=6 failed=2"]
    # no per-event "already processed" rows
    assert conn.execute("SELECT COUNT(*) FROM runs_log WHERE detail LIKE '%already processed%'").fetchone()[0] == 0


def test_unknown_domain_is_failed_with_clear_error(conn):
    run(conn, SAMPLES, clock=CLOCK)
    row = conn.execute("SELECT status, detail, alerted FROM runs_log WHERE step='event:evt_2005'").fetchone()
    assert row["status"] == "failed" and row["alerted"] == 0
    assert "no Clay enrichment for domain not-in-clay-export.example" in row["detail"]
    assert conn.execute("SELECT COUNT(*) FROM leads WHERE event_id='evt_2005'").fetchone()[0] == 0


def test_missing_domain_is_failed(conn):
    run(conn, SAMPLES, clock=CLOCK)
    row = conn.execute("SELECT status, detail FROM runs_log WHERE step='event:evt_2006'").fetchone()
    assert row["status"] == "failed" and "no company domain" in row["detail"]


def test_bad_event_does_not_stop_the_batch(conn, tmp_path):
    write_event(tmp_path, "evt_a", "nope.example", requested_at="2026-11-30T09:00:00Z")
    write_event(tmp_path, "evt_b", "retool.com", requested_at="2026-11-30T10:00:00Z")
    (tmp_path / "broken.json").write_text("{not json")
    result = run(conn, tmp_path, clock=CLOCK)
    assert (result["new"], result["failed"]) == (1, 2)


def test_requester_email_is_never_stored(conn):
    run(conn, SAMPLES, clock=CLOCK)
    dump = "\n".join(conn.iterdump())
    assert "@example.com" not in dump  # no requester email anywhere in the database


def test_events_processed_in_requested_at_order_not_filename_order(conn, tmp_path):
    # file names sort the opposite way to requested_at
    write_event(tmp_path, "evt_z_first", "retool.com", requested_at="2026-11-30T09:00:00Z")
    write_event(tmp_path, "evt_a_second", "retool.com", requested_at="2026-11-30T10:00:00Z")
    run(conn, tmp_path, clock=CLOCK)
    owners = dict(conn.execute("SELECT event_id, owner FROM leads").fetchall())
    assert owners == {"evt_z_first": "Casey Nguyen", "evt_a_second": "Riley Park"}


def test_missing_enrichment_fields_still_route_to_nurture(conn, tmp_path):
    conn.execute("INSERT INTO accounts (domain, company_name) VALUES ('bare.example', 'Bare')")
    write_event(tmp_path, "evt_bare", "bare.example", role="COO")
    run(conn, tmp_path, clock=CLOCK)
    row = conn.execute("SELECT score, band, team, owner FROM leads").fetchone()
    assert tuple(row) == (0, "nurture", "Nurture", None)
