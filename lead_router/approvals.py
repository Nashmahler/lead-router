"""The approval gate. Every draft starts 'pending'; only a person moves it forward.

This module is the only place that changes approvals.status. The one way to send is
send_approved(), which flips approved -> sent in a single SQL statement and only then
posts to Slack. Database triggers in schema.sql back this up: even a hand-written
UPDATE can't mark an unapproved draft as sent.
"""
from datetime import datetime, timezone

from . import slack


class ApprovalError(Exception):
    """An approval step was refused (wrong status, unknown id, missing name or reason)."""


class NotApprovedError(ApprovalError):
    """Someone tried to send a draft that is not approved."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log_run(conn, step, status, detail):
    with conn:
        conn.execute(
            "INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, ?, ?)",
            (_now(), step, status, detail),
        )


def create_draft(conn, lead_id, draft, clock=_now):
    """Save a new draft. There is no status argument on purpose: it is always 'pending'."""
    with conn:
        cur = conn.execute(
            "INSERT INTO approvals (lead_id, draft, created_at) VALUES (?, ?, ?)", (lead_id, draft, clock())
        )
    return cur.lastrowid


def get_approval(conn, approval_id):
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        raise ApprovalError(f"no approval with id {approval_id}")
    return row


def _lead_and_account(conn, lead_id):
    lead = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
    account = conn.execute("SELECT * FROM accounts WHERE domain = ?", (lead["domain"],)).fetchone()
    return lead, account


def _decide(conn, approval_id, new_status, by, reason=None):
    by = (by or "").strip()
    if not by:
        raise ApprovalError("a name is required to approve or reject (use --by)")
    step = f"{new_status} approval {approval_id}"
    with conn:
        # The status check is part of the UPDATE, so only a pending draft can be decided.
        cur = conn.execute(
            """UPDATE approvals SET status = ?, decided_by = ?, decided_at = ?, reason = ?
               WHERE id = ? AND status = 'pending'""",
            (new_status, by, _now(), reason, approval_id),
        )
    if cur.rowcount == 0:
        current = get_approval(conn, approval_id)["status"]  # raises if the id is unknown
        message = f"approval {approval_id} is {current}; only a pending draft can be {new_status}"
        log_run(conn, step, "failed", message)
        raise ApprovalError(message)
    log_run(conn, step, "ok", f"{new_status} by {by}")


def approve(conn, approval_id, by):
    _decide(conn, approval_id, "approved", by)


def reject(conn, approval_id, by, reason, post=slack.post):
    """Reject a pending draft. A reason is required so the team can see why."""
    reason = (reason or "").strip()
    if not reason:
        raise ApprovalError("a reason is required to reject (use --reason)")
    _decide(conn, approval_id, "rejected", by, reason)
    try:  # the rejection already stands; a Slack problem is logged (and alerted later), not fatal
        post(slack.rejected_message(approval_id, by.strip(), reason))
    except slack.SlackError as exc:
        log_run(conn, f"notify rejection {approval_id}", "failed", str(exc))


def send_approved(conn, approval_id, post=slack.post):
    """Send a draft (post it to Slack), but only if a person approved it. The only way to send."""
    step = f"send approval {approval_id}"
    with conn:
        # Check and change in ONE statement: it only matches an approved draft and moves it
        # to 'sent' at once, so the same draft can't be sent twice.
        cur = conn.execute("UPDATE approvals SET status = 'sent' WHERE id = ? AND status = 'approved'",
                           (approval_id,))
    if cur.rowcount == 0:
        current = get_approval(conn, approval_id)["status"]
        message = f"approval {approval_id} is {current}, not approved: nothing was sent"
        log_run(conn, step, "failed", message)
        raise NotApprovedError(message)

    row = get_approval(conn, approval_id)
    lead, account = _lead_and_account(conn, row["lead_id"])
    try:
        post(slack.sent_message(row, lead, account))
    except Exception as exc:
        with conn:  # delivery failed: put it back to approved so a person can retry
            conn.execute("UPDATE approvals SET status = 'approved' WHERE id = ? AND status = 'sent'",
                         (approval_id,))
        detail = str(exc) if isinstance(exc, slack.SlackError) else type(exc).__name__
        log_run(conn, step, "failed", f"delivery failed, still approved: {detail}")
        raise
    log_run(conn, step, "ok", f"sent for {account['company_name']} (rep {lead['owner']})")
