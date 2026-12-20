"""Draft a first-touch email for each new hot or warm lead: one Claude call, saved as pending.

The model only writes the words. Which leads get a draft, who the rep is and every fact
in the prompt come from the database. Nurture leads get no draft.

Rules enforced here, in code:
- At most MAX_CALLS_PER_LEAD (2) Claude calls per lead, counted in runs_log. A slot is
  taken before the call and kept even if the call fails, so retries can't run away.
- A reply cut off at max_tokens is a failure: nothing is saved.
- A lead gets one draft. If it already has one (any status), it is skipped.
"""
import os
from datetime import datetime, timezone

from . import slack
from .approvals import create_draft

MODEL = "claude-haiku-5-5"
KEY_VAR = "LEADROUTER_API_KEY"  # not ANTHROPIC_API_KEY; passed to the client explicitly
MAX_TOKENS = 600
MAX_CALLS_PER_LEAD = 2
DRAFT_BANDS = ("hot", "warm")
SAMPLE_LABEL = f"[SAMPLE DRAFT: {KEY_VAR} is not set, so Claude was not called]"


class DraftError(Exception):
    """The draft could not be written. The message is safe to log."""


class CallLimitError(DraftError):
    """This lead has already used all its Claude calls."""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def calls_used(conn, event_id):
    return conn.execute("SELECT COUNT(*) FROM runs_log WHERE step = ?", (f"claude call {event_id}",)).fetchone()[0]


def _reserve_call(conn, event_id):
    """Count this lead's calls and take one slot in ONE statement, so two runs can't both slip under the cap."""
    step = f"claude call {event_id}"
    with conn:
        cur = conn.execute(
            """INSERT INTO runs_log (ran_at, step, status, detail)
               SELECT ?, ?, 'ok', 'call reserved'
               WHERE (SELECT COUNT(*) FROM runs_log WHERE step = ?) < ?""",
            (_now(), step, step, MAX_CALLS_PER_LEAD),
        )
    return cur.rowcount == 1


def build_prompt(lead, account):
    return (
        "Write a short first-touch email (under 120 words) from a sales rep at Juniper Labs, "
        "a fictional company that sells lead-routing software, replying to an inbound demo request.\n"
        f"Company: {account['company_name']}\n"
        f"Industry: {account['industry'] or 'unknown'}\n"
        f"Employees: {account['employee_count'] or 'unknown'}\n"
        f"Requester's role: {lead['requester_role'] or 'unknown'}\n"
        f"What they wrote: {lead['message'] or '(nothing)'}\n"
        f"Rep's name: {lead['owner']}\n\n"
        "Rules: the first line is 'Subject: ...'. Greet them as 'Hi there' (we don't have their name). "
        "Refer to what they wrote. Offer two time slots as placeholders: [time 1] and [time 2]. "
        "Sign off with the rep's first name only. Don't mention pricing, customers, numbers, "
        "features, or anything not listed above."
    )


def _make_client(api_key):
    import anthropic  # imported here so tests and the sample path work without it

    return anthropic.Anthropic(api_key=api_key)


def ask_claude(client, lead, account):
    response = client.messages.create(
        model=MODEL, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": build_prompt(lead, account)}],
    )
    if getattr(response, "stop_reason", None) == "max_tokens":
        raise DraftError(f"reply was cut off at {MAX_TOKENS} tokens, so it is not saved")
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    if not text:
        raise DraftError("Claude returned an empty reply")
    return text


def sample_draft(lead, account):
    first = (lead["owner"] or "The Juniper Labs team").split()[0]
    return (
        f"{SAMPLE_LABEL}\n"
        f"Subject: Your demo request, {account['company_name']}\n\n"
        f"Hi there,\n\nThanks for reaching out about lead routing. Would [time 1] or [time 2] work "
        f"for a short call?\n\n{first}"
    )


def leads_needing_drafts(conn):
    return conn.execute(
        f"""SELECT l.* FROM leads l
            WHERE l.band IN ({",".join("?" * len(DRAFT_BANDS))}) AND l.owner IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM approvals a WHERE a.lead_id = l.id)
              -- a partner-registered deal: the partner owns first contact, so no cold email
              AND l.event_id NOT IN (SELECT registration_id FROM partner_registrations)
            ORDER BY l.requested_at, l.id""",
        DRAFT_BANDS,
    ).fetchall()


def draft_for_lead(conn, lead, client=None):
    """Write and save one pending draft. Returns the approval id. Raises DraftError on failure."""
    account = conn.execute("SELECT * FROM accounts WHERE domain = ?", (lead["domain"],)).fetchone()
    if client is None:
        text = sample_draft(lead, account)
    else:
        if not _reserve_call(conn, lead["event_id"]):
            raise CallLimitError(f"{lead['event_id']} already used {MAX_CALLS_PER_LEAD} Claude calls; not calling again")
        try:
            text = ask_claude(client, lead, account)
        except DraftError:
            raise
        except Exception as exc:  # log only the type: SDK errors can echo request details
            raise DraftError(f"Claude call failed ({type(exc).__name__})") from None
    return create_draft(conn, lead["id"], text), text, account


def draft_all(conn, client=None, post=slack.post, out=print):
    """Draft every hot/warm lead that has none yet. One failure doesn't stop the others.

    Failures are logged once per lead and message (alerted later by alerts.alert_new_failures)."""
    if client is None and os.environ.get(KEY_VAR, "").strip():
        client = _make_client(os.environ[KEY_VAR].strip())
    result = {"drafted": 0, "failed": 0}
    for lead in leads_needing_drafts(conn):
        step = f"draft:{lead['event_id']}"
        try:
            approval_id, text, account = draft_for_lead(conn, lead, client)
        except DraftError as exc:
            _fail_once(conn, step, str(exc))
            result["failed"] += 1
            out(f"FAILED   draft for {lead['event_id']}: {exc}")
            continue
        result["drafted"] += 1
        out(f"DRAFTED  #{approval_id} for {lead['event_id']} (pending approval)")
        try:
            post(slack.pending_message(approval_id, lead, account, text))
        except slack.SlackError as exc:
            _fail_once(conn, f"notify draft {approval_id}", str(exc))
    return result


def _fail_once(conn, step, detail):
    with conn:
        seen = conn.execute("SELECT 1 FROM runs_log WHERE step = ? AND status = 'failed' AND detail = ?",
                            (step, detail)).fetchone()
        if not seen:
            conn.execute("INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, 'failed', ?)",
                         (_now(), step, detail))
