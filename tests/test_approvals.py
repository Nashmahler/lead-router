import sqlite3

import pytest

from lead_router import approvals, slack
from lead_router.approvals import ApprovalError, NotApprovedError

from .helpers import Recorder, lead_by_event, processed_db


@pytest.fixture
def conn():
    return processed_db()


@pytest.fixture
def draft_id(conn):
    return approvals.create_draft(conn, lead_by_event(conn, "evt_2007")["id"], "Subject: hi\n\nHi there")


def status(conn, approval_id):
    return approvals.get_approval(conn, approval_id)["status"]


def test_new_draft_is_pending(conn, draft_id):
    assert status(conn, draft_id) == "pending"


def test_unapproved_draft_can_never_be_sent(conn, draft_id):
    post = Recorder()
    with pytest.raises(NotApprovedError):
        approvals.send_approved(conn, draft_id, post=post)
    assert post.messages == [] and status(conn, draft_id) == "pending"


def test_database_trigger_blocks_sending_unapproved_even_with_raw_sql(conn, draft_id):
    with pytest.raises(sqlite3.IntegrityError, match="only an approved draft can be sent"):
        conn.execute("UPDATE approvals SET status = 'sent' WHERE id = ?", (draft_id,))


def test_database_trigger_blocks_inserting_a_draft_already_sent_or_approved(conn):
    lead_id = lead_by_event(conn, "evt_2008")["id"]
    for bad in ("sent", "approved"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO approvals (lead_id, draft, status, created_at) VALUES (?, 'x', ?, 'now')",
                         (lead_id, bad))


def test_rejected_is_final_in_the_database(conn, draft_id):
    approvals.reject(conn, draft_id, "Lena", "too generic", post=Recorder())
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE approvals SET status = 'approved' WHERE id = ?", (draft_id,))


def test_approve_then_send_posts_once_and_marks_sent(conn, draft_id):
    post = Recorder()
    approvals.approve(conn, draft_id, "Avery Stone")
    approvals.send_approved(conn, draft_id, post=post)
    assert status(conn, draft_id) == "sent" and len(post.messages) == 1
    assert "Retool" in post.messages[0] and "Avery Stone" in post.messages[0]
    with pytest.raises(NotApprovedError):  # a second send is refused
        approvals.send_approved(conn, draft_id, post=post)
    assert len(post.messages) == 1


def test_a_name_is_required_to_approve(conn, draft_id):
    with pytest.raises(ApprovalError, match="name is required"):
        approvals.approve(conn, draft_id, "  ")


def test_a_reason_is_required_to_reject(conn, draft_id):
    with pytest.raises(ApprovalError, match="reason is required"):
        approvals.reject(conn, draft_id, "Lena", "")
    assert status(conn, draft_id) == "pending"


def test_only_pending_can_be_decided_and_the_refusal_is_logged(conn, draft_id):
    approvals.reject(conn, draft_id, "Lena", "too generic", post=Recorder())
    with pytest.raises(ApprovalError, match="is rejected"):
        approvals.approve(conn, draft_id, "Avery Stone")
    row = conn.execute("SELECT status FROM runs_log WHERE step = ?", (f"approved approval {draft_id}",)).fetchone()
    assert row["status"] == "failed"


def test_unknown_id_is_refused(conn):
    with pytest.raises(ApprovalError, match="no approval with id 999"):
        approvals.approve(conn, 999, "Avery Stone")


def test_failed_delivery_puts_it_back_to_approved(conn, draft_id):
    approvals.approve(conn, draft_id, "Avery Stone")
    with pytest.raises(slack.SlackError):
        approvals.send_approved(conn, draft_id, post=Recorder(fail=slack.SlackError("Slack post failed (HTTP 500)")))
    assert status(conn, draft_id) == "approved"
    approvals.send_approved(conn, draft_id, post=Recorder())  # a retry works
    assert status(conn, draft_id) == "sent"


def test_slack_trouble_on_reject_does_not_undo_the_rejection(conn, draft_id):
    approvals.reject(conn, draft_id, "Lena", "too generic", post=Recorder(fail=slack.SlackError("down")))
    assert status(conn, draft_id) == "rejected"
