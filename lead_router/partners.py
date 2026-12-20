"""Partner deal registration: who gets credit when a consulting partner brings in a deal.

The rules, all applied here in code (never by the model):
  1. One registration per company at a time. The first one wins and protects the deal for
     registration_days (data/partners.yaml). Once it expires, another partner may register.
  2. A second partner registering a protected company is saved as a 'conflict' for the
     partner manager to sort out. It is never silently dropped and creates no lead.
  3. If the company already sent a direct demo request in the last direct_lookback_days,
     the registration is saved as 'already_in_pipeline' and creates no lead.
  4. An accepted registration becomes a lead, scored and routed like any other.
  5. A direct demo request for a company while a registration is in force is credited to
     that partner (the lead_partner_credit view in schema.sql).

Running the same events twice changes nothing: registration_id and event_id are UNIQUE.
"""
from datetime import datetime, timedelta, timezone

from . import slack
from .config import DATA, _load, load_icp, load_routing
from .db import get_account
from .domains import normalize_domain
from .pipeline import _log, _log_failure_once, _utc_now, load_events, process_event


def load_partners(path=None):
    return _load(path or DATA / "partners.yaml")


def _utc(text):
    """'2026-12-01T15:00:00Z' (or with an offset) -> the same instant as YYYY-MM-DDTHH:MM:SSZ, or None."""
    try:
        moment = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _shift(stamp, days):
    moment = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return (moment + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def register(conn, event, config, icp, routing, now):
    """Apply the rules to one deal.registered event. Returns ('new' | 'already_processed' | 'failed', message)."""
    reg_id = event.get("id")
    if not reg_id:
        return "failed", "registration has no id; skipped"
    if conn.execute("SELECT 1 FROM partner_registrations WHERE registration_id = ?", (reg_id,)).fetchone():
        return "already_processed", f"{reg_id} already processed"

    partner_id = (event.get("partner") or {}).get("id")
    partner = (config.get("partners") or {}).get(partner_id)
    if partner is None:
        return "failed", f"{reg_id}: partner '{partner_id}' is not in data/partners.yaml; skipped"
    registered_at = _utc(event.get("registered_at"))
    if registered_at is None:
        return "failed", f"{reg_id}: registered_at is missing or has no timezone; skipped"
    domain = normalize_domain((event.get("company") or {}).get("domain"))
    if domain is None:
        return "failed", f"{reg_id} has no company domain; skipped"
    if get_account(conn, domain) is None:
        return "failed", f"no Clay enrichment for domain {domain} ({reg_id}); skipped, not guessed"

    expires_at = _shift(registered_at, int(config.get("registration_days", 90)))
    status, conflict_with = "registered", None

    # Rule 1-2: another partner's registration still in force when this one arrived.
    holder = conn.execute(
        """SELECT registration_id, partner_name FROM partner_registrations
           WHERE domain = ? AND status = 'registered' AND registered_at <= ? AND expires_at > ?
           ORDER BY registered_at LIMIT 1""",
        (domain, registered_at, registered_at),
    ).fetchone()
    if holder:
        status, conflict_with = "conflict", holder["registration_id"]
    else:
        # Rule 3: a recent direct demo request (leads created by registrations don't count).
        since = _shift(registered_at, -int(config.get("direct_lookback_days", 90)))
        direct = conn.execute(
            """SELECT event_id FROM leads
               WHERE domain = ? AND requested_at >= ? AND requested_at < ?
                 AND event_id NOT IN (SELECT registration_id FROM partner_registrations)
               ORDER BY requested_at LIMIT 1""",
            (domain, since, registered_at),
        ).fetchone()
        if direct:
            status, conflict_with = "already_in_pipeline", direct["event_id"]

    conn.execute(
        """INSERT INTO partner_registrations (registration_id, partner_id, partner_name, domain,
                                              registered_at, expires_at, status, conflict_with, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (reg_id, partner_id, partner["name"], domain, registered_at, expires_at, status, conflict_with, now),
    )
    if status == "conflict":
        return "new", f"{reg_id} {domain}: CONFLICT, {holder['partner_name']} registered it first ({conflict_with})"
    if status == "already_in_pipeline":
        return "new", f"{reg_id} {domain}: ALREADY IN PIPELINE, direct request {conflict_with} came first"

    # Rule 4: the accepted registration becomes a lead, scored and routed like any other.
    outcome, message = process_event(conn, {
        "id": reg_id, "requested_at": registered_at, "company": {"domain": domain},
        "requester": {"role": event.get("contact_role")},
        "message": f"Registered by {partner['name']}: {event.get('message') or ''}".strip(),
    }, icp, routing, now)
    if outcome != "new":  # roll the registration back with the transaction
        raise RuntimeError(f"{reg_id}: registration saved but lead not created ({message})")
    return "new", f"{message} [registered by {partner['name']}, protected until {expires_at[:10]}]"


def run(conn, events_dir=None, config=None, icp=None, routing=None, clock=_utc_now):
    """Process partner registrations and any direct demo requests in events_dir, in time order."""
    config = config or load_partners()
    icp = icp or load_icp()
    routing = routing or load_routing()
    ran_at = clock()
    events, bad_files = load_events(events_dir or DATA / "partner_events")
    result = {"new": 0, "already_processed": 0, "failed": 0, "lines": []}

    def record_failure(step, message):
        with conn:
            _log_failure_once(conn, ran_at, step, message)
        result["failed"] += 1
        result["lines"].append(f"FAILED  {message}")

    for name, message in bad_files:
        record_failure(f"file:{name}", message)

    for event in events:
        step = f"partner:{event.get('id') or 'unknown'}"
        try:
            with conn:  # one transaction per event: saved whole or not at all
                if event.get("event") == "deal.registered":
                    outcome, message = register(conn, event, config, icp, routing, ran_at)
                else:
                    outcome, message = process_event(conn, event, icp, routing, ran_at)
                    credit = conn.execute(
                        "SELECT partner_name FROM lead_partner_credit WHERE event_id = ?", (event.get("id"),)
                    ).fetchone()
                    if outcome == "new" and credit:
                        message += f" [credited to {credit['partner_name']}]"
        except Exception as exc:  # one bad event must not stop the batch
            outcome, message = "failed", f"{step} crashed: {type(exc).__name__}: {exc}"
        if outcome == "failed":
            record_failure(step, message)
        else:
            result[outcome] += 1
            result["lines"].append(f"{outcome.upper():<17} {message}")

    with conn:
        _log(conn, ran_at, "partner_run_summary", "ok",
             f"new={result['new']} already_processed={result['already_processed']} failed={result['failed']}")
    return result


# --- Slack: tell the partner manager, once per registration or credited lead ---

def partner_message(row, manager, now=None):
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    company = slack.escape(row["company_name"])
    partner = slack.escape(row["partner_name"])
    who = slack.escape(manager)
    if row["status"] == "registered":
        return (f":handshake: *{who}: {partner} registered {company}*\n"
                f"{'Protected until' if row['expires_at'] > now else 'Expired on'} {row['expires_at'][:10]}. Routed to {slack.escape(row['rep'] or 'the Nurture queue')}.")
    if row["status"] == "conflict":
        return (f":warning: *{who}: registration conflict on {company}*\n"
                f"{partner} tried to register it, but {row['conflict_with']} already holds it. "
                f"No lead was created; please sort it out with both partners.")
    return (f":information_source: *{who}: {partner} registered {company}, but it's already in pipeline*\n"
            f"Direct request {row['conflict_with']} came first, so no partner credit. Let the partner know.")


def credit_message(row, manager):
    return (f":moneybag: *{slack.escape(manager)}: new direct request from {slack.escape(row['company_name'])}* "
            f"is credited to {slack.escape(row['partner_name'])} (their registration {row['registration_id']} "
            f"is in force). Rep: {slack.escape(row['rep'] or 'Nurture queue')}.")


def notify_partner_updates(conn, config=None, post=slack.post):
    """Post each new registration outcome and each credited direct lead once. Returns messages posted."""
    config = config or load_partners()
    managers = {pid: p.get("manager", "Partner team") for pid, p in (config.get("partners") or {}).items()}
    posted = 0
    regs = conn.execute(
        """SELECT r.*, a.company_name, COALESCE(l.owner, l.team) AS rep
           FROM partner_registrations r JOIN accounts a ON a.domain = r.domain
           LEFT JOIN leads l ON l.event_id = r.registration_id
           WHERE NOT EXISTS (SELECT 1 FROM runs_log g WHERE g.step = 'notify partner ' || r.registration_id
                             AND g.status = 'ok')
           ORDER BY r.registered_at"""
    ).fetchall()
    credits = conn.execute(
        """SELECT c.event_id, c.registration_id, c.partner_id, c.partner_name, a.company_name,
                  COALESCE(l.owner, l.team) AS rep
           FROM lead_partner_credit c JOIN leads l ON l.id = c.lead_id JOIN accounts a ON a.domain = l.domain
           WHERE c.event_id <> c.registration_id
             AND NOT EXISTS (SELECT 1 FROM runs_log g WHERE g.step = 'notify credit ' || c.event_id
                             AND g.status = 'ok')
           ORDER BY l.requested_at"""
    ).fetchall()
    outbox = [(f"notify partner {r['registration_id']}", partner_message(r, managers.get(r["partner_id"], ""))) for r in regs]
    outbox += [(f"notify credit {c['event_id']}", credit_message(c, managers.get(c["partner_id"], ""))) for c in credits]
    for step, text in outbox:
        try:
            post(text)
        except slack.SlackError as exc:
            with conn:
                _log_failure_once(conn, _utc_now(), step, str(exc))
            continue
        with conn:
            _log(conn, _utc_now(), step, "ok", "posted")
        posted += 1
    return posted
