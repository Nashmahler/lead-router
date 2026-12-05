"""Slack delivery through one incoming webhook, with a console fallback.

The webhook URL is a secret: it is read from LEADROUTER_SLACK_WEBHOOK and is never
printed, logged or put in an error message. Without it, every message is printed to
the console instead, so the whole project still runs with no Slack.

"Sending" a first-touch email in this project means posting the approved draft here.
No real email is ever sent to a prospect.
"""
import os
import sys

import requests

WEBHOOK_VAR = "LEADROUTER_SLACK_WEBHOOK"
TIMEOUT_SECONDS = 10


class SlackError(Exception):
    """A message could not be delivered. The text never contains the webhook URL."""


def is_configured():
    return bool(os.environ.get(WEBHOOK_VAR, "").strip())


def escape(text):
    """Slack treats & < > as markup, so escape anything we did not write ourselves."""
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def post(text, *, stream=None, session=None):
    """Send one message. Returns True if it went to Slack, False if it was printed instead."""
    url = os.environ.get(WEBHOOK_VAR, "").strip()
    if not url:
        print(f"[console, no {WEBHOOK_VAR}]\n{text}", file=stream or sys.stdout)
        return False
    try:
        response = (session or requests).post(url, json={"text": text}, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as exc:
        # Only the exception's class name: its text can include the URL.
        raise SlackError(f"Slack post failed ({type(exc).__name__})") from None
    if not response.ok:
        raise SlackError(f"Slack post failed (HTTP {response.status_code})")
    return True


# --- message text (all built here so tests can check them) ---

def hot_lead_message(lead, account):
    reasons = ", ".join(lead.get("reasons") or []) or "see score_reasons"
    return (
        f":fire: *New hot lead for {escape(lead['owner'])}* ({escape(lead['team'])})\n"
        f"{escape(account['company_name'])} ({escape(lead['domain'])}), score {lead['score']}: {escape(reasons)}\n"
        f"Requester role: {escape(lead['requester_role'] or 'unknown')}\n"
        f"Request: {escape(lead['message'] or '(no message)')}"
    )


def pending_message(approval_id, lead, account, draft):
    return (
        f":hourglass_flowing_sand: *Draft #{approval_id} waiting for approval* "
        f"({escape(account['company_name'])}, {lead['band']} lead, rep {escape(lead['owner'])})\n"
        f"Nothing has been sent. To release it, run the *Approve* workflow with approval id "
        f"*{approval_id}* and your name; to turn it down, run *Reject* with a reason.\n"
        f"--- DRAFT ---\n{escape(draft)}"
    )


def sent_message(approval, lead, account):
    return (
        f":white_check_mark: *Draft #{approval['id']} sent* to the requester at "
        f"{escape(account['company_name'])} (demo: posted here, no real email)\n"
        f"_Approved by {escape(approval['decided_by'] or 'unknown')}, rep {escape(lead['owner'])}_\n\n"
        f"{escape(approval['draft'])}"
    )


def rejected_message(approval_id, by, reason):
    return f":x: Draft #{approval_id} rejected by {escape(by)}: {escape(reason)}"

