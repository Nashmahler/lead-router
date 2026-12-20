import json

import pytest

from lead_router import partners
from lead_router.config import DATA
from lead_router.db import connect, load_accounts
from lead_router.draft import leads_needing_drafts
from lead_router.pipeline import run as run_direct

from .helpers import Recorder

CLOCK = lambda: "2026-12-05T20:00:00+00:00"  # noqa: E731
CONFIG = {"registration_days": 90, "direct_lookback_days": 90,
          "partners": {"north": {"name": "North Co", "manager": "Dana"},
                       "key": {"name": "Key Group", "manager": "Dana"}}}


@pytest.fixture
def conn():
    c = connect(":memory:")
    load_accounts(c)
    return c


def reg(folder, reg_id, partner, domain, at, role="VP Operations"):
    (folder / f"{reg_id}.json").write_text(json.dumps({
        "event": "deal.registered", "id": reg_id, "registered_at": at, "partner": {"id": partner},
        "company": {"domain": domain}, "contact_role": role, "message": "note"}))


def demo(folder, event_id, domain, at):
    (folder / f"{event_id}.json").write_text(json.dumps({
        "event": "demo.requested", "id": event_id, "requested_at": at, "requester": {"role": "VP Sales"},
        "company": {"domain": domain}, "message": "hi"}))


def statuses(conn):
    return {r["registration_id"]: (r["status"], r["conflict_with"])
            for r in conn.execute("SELECT * FROM partner_registrations")}


def test_first_registration_wins_and_second_is_a_conflict(conn, tmp_path):
    reg(tmp_path, "r1", "north", "vercel.com", "2026-12-02T10:00:00Z")
    reg(tmp_path, "r2", "key", "vercel.com", "2026-12-03T10:00:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert statuses(conn) == {"r1": ("registered", None), "r2": ("conflict", "r1")}
    # only the winning registration became a lead
    assert [r[0] for r in conn.execute("SELECT event_id FROM leads")] == ["r1"]


def test_registration_expires_after_90_days(conn, tmp_path):
    reg(tmp_path, "r1", "north", "mercury.com", "2026-08-03T16:00:00Z")
    reg(tmp_path, "r2", "key", "mercury.com", "2026-11-01T16:00:00Z")  # exactly 90 days later: expired
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert statuses(conn) == {"r1": ("registered", None), "r2": ("registered", None)}
    expires = conn.execute("SELECT expires_at FROM partner_registrations WHERE registration_id='r1'").fetchone()[0]
    assert expires == "2026-11-01T16:00:00Z"


def test_one_second_before_expiry_is_still_a_conflict(conn, tmp_path):
    reg(tmp_path, "r1", "north", "mercury.com", "2026-08-03T16:00:00Z")
    reg(tmp_path, "r2", "key", "mercury.com", "2026-11-01T15:59:59Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert statuses(conn)["r2"] == ("conflict", "r1")


def test_recent_direct_request_means_already_in_pipeline(conn, tmp_path):
    demo(tmp_path, "evt_9", "retool.com", "2026-11-30T15:00:00Z")
    reg(tmp_path, "r1", "north", "retool.com", "2026-12-03T11:45:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert statuses(conn) == {"r1": ("already_in_pipeline", "evt_9")}
    assert conn.execute("SELECT COUNT(*) FROM lead_partner_credit").fetchone()[0] == 0


def test_old_direct_request_does_not_block_a_registration(conn, tmp_path):
    demo(tmp_path, "evt_9", "retool.com", "2026-08-01T15:00:00Z")  # more than 90 days before
    reg(tmp_path, "r1", "north", "retool.com", "2026-12-03T11:45:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert statuses(conn)["r1"] == ("registered", None)


def test_direct_request_during_registration_is_credited_to_the_partner(conn, tmp_path):
    reg(tmp_path, "r1", "north", "vercel.com", "2026-12-02T10:00:00Z")
    demo(tmp_path, "evt_9", "vercel.com", "2026-12-04T17:20:00Z")
    result = partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert any("credited to North Co" in line for line in result["lines"])
    credit = {r["event_id"]: r["partner_name"] for r in conn.execute("SELECT * FROM lead_partner_credit")}
    assert credit == {"r1": "North Co", "evt_9": "North Co"}


def test_rerun_changes_nothing(conn, tmp_path):
    reg(tmp_path, "r1", "north", "vercel.com", "2026-12-02T10:00:00Z")
    reg(tmp_path, "r2", "key", "vercel.com", "2026-12-03T10:00:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    before = [tuple(r) for r in conn.execute("SELECT * FROM partner_registrations")]
    leads = conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
    again = partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert (again["new"], again["already_processed"]) == (0, 2)
    assert [tuple(r) for r in conn.execute("SELECT * FROM partner_registrations")] == before
    assert conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == leads


@pytest.mark.parametrize("partner,domain,at,expected", [
    ("unknown", "vercel.com", "2026-12-02T10:00:00Z", "not in data/partners.yaml"),
    ("north", "not-enriched.example", "2026-12-02T10:00:00Z", "no Clay enrichment"),
    ("north", "vercel.com", "2026-12-02T10:00:00", "no timezone"),
])
def test_bad_registrations_are_logged_not_guessed(conn, tmp_path, partner, domain, at, expected):
    reg(tmp_path, "r1", partner, domain, at)
    result = partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert result["failed"] == 1 and expected in result["lines"][0]
    assert conn.execute("SELECT COUNT(*) FROM partner_registrations").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM runs_log WHERE status='failed'").fetchone()[0] == 1


def test_partner_registered_leads_get_no_cold_email_draft(conn, tmp_path):
    reg(tmp_path, "r1", "north", "vercel.com", "2026-12-02T10:00:00Z")
    demo(tmp_path, "evt_9", "brex.com", "2026-12-04T17:20:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    assert [r["event_id"] for r in leads_needing_drafts(conn)] == ["evt_9"]


def test_partner_manager_is_told_once(conn, tmp_path):
    reg(tmp_path, "r1", "north", "vercel.com", "2026-12-02T10:00:00Z")
    reg(tmp_path, "r2", "key", "vercel.com", "2026-12-03T10:00:00Z")
    demo(tmp_path, "evt_9", "vercel.com", "2026-12-04T17:20:00Z")
    partners.run(conn, tmp_path, CONFIG, clock=CLOCK)
    post = Recorder()
    assert partners.notify_partner_updates(conn, CONFIG, post) == 3
    joined = "\n".join(post.messages)
    assert "North Co registered Vercel" in joined and "conflict on Vercel" in joined and "credited to North Co" in joined
    assert partners.notify_partner_updates(conn, CONFIG, post) == 0  # nothing new: nothing posted


def test_sample_partner_events_end_to_end(conn):
    run_direct(conn, clock=CLOCK)
    result = partners.run(conn, clock=CLOCK)
    assert (result["new"], result["already_processed"], result["failed"]) == (6, 0, 1)
    assert statuses(conn) == {
        "reg_3001": ("registered", None), "reg_3002": ("registered", None), "reg_3003": ("registered", None),
        "reg_3004": ("conflict", "reg_3003"), "reg_3005": ("already_in_pipeline", "evt_2007")}
