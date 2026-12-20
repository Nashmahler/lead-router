"""Process demo-request events: join to Clay data, score, route, save, log.

Re-running the same events changes nothing: leads.event_id is UNIQUE and already-seen
events are skipped before scoring or routing. Each run writes one summary row to runs_log.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from .config import DATA, load_icp, load_routing
from .db import assigned_counts, get_account
from .domains import normalize_domain
from .routing import route
from .scoring import score_lead


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_events(events_dir):
    """Returns (events, bad_files). Events are sorted by time so round-robin order is stable."""
    events, bad = [], []
    for path in sorted(Path(events_dir).glob("*.json")):
        try:
            events.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            bad.append((path.name, f"unreadable event file: {exc}"))
    # Partner registrations carry registered_at instead of requested_at; both sort on one timeline.
    events.sort(key=lambda e: str(e.get("requested_at") or e.get("registered_at") or ""))
    return events, bad


def _log(conn, ran_at, step, status, detail):
    conn.execute(
        "INSERT INTO runs_log (ran_at, step, status, detail) VALUES (?, ?, ?, ?)",
        (ran_at, step, status, detail),
    )


def _log_failure_once(conn, ran_at, step, detail):
    """A failure is logged the first time only, so re-runs don't repeat it (and later alert twice)."""
    seen = conn.execute(
        "SELECT 1 FROM runs_log WHERE step = ? AND status = 'failed' AND detail = ?", (step, detail)
    ).fetchone()
    if not seen:
        _log(conn, ran_at, step, "failed", detail)


def process_event(conn, event, icp, routing, now):
    """Returns ('new' | 'already_processed' | 'failed', message)."""
    event_id = event.get("id")
    if not event_id:
        return "failed", "event has no id; skipped"

    if conn.execute("SELECT 1 FROM leads WHERE event_id = ?", (event_id,)).fetchone():
        return "already_processed", f"{event_id} already processed"

    domain = normalize_domain((event.get("company") or {}).get("domain"))
    if domain is None:
        return "failed", f"{event_id} has no company domain; skipped"

    account = get_account(conn, domain)
    if account is None:
        return "failed", f"no Clay enrichment for domain {domain} ({event_id}); skipped, not guessed"

    requester = event.get("requester") or {}
    role = requester.get("role")  # the requester's email is deliberately never read or stored
    score, reasons, band = score_lead(
        {
            "Employee Count": account["employee_count"],
            "Industry": account["industry"],
            "Country": account["country"],
            "requester_role": role,
        },
        icp,
    )
    team, owner = route(band, account["country"], account["employee_count"], routing, assigned_counts(conn))

    cur = conn.execute(
        """
        INSERT INTO leads (event_id, domain, requester_role, message, requested_at,
                           score, score_reasons, band, team, owner, routed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(event_id) DO NOTHING
        """,
        (event_id, domain, role, event.get("message"), event.get("requested_at"),
         score, json.dumps(reasons), band, team, owner, now),
    )
    if cur.rowcount == 0:  # lost a race with another run; treat as already processed
        return "already_processed", f"{event_id} already processed"
    return "new", f"{event_id} {domain}: score {score} ({band}) -> {team}" + (f" / {owner}" if owner else "")


def run(conn, events_dir=None, icp=None, routing=None, clock=_utc_now):
    """Process every event in events_dir. Returns {'new', 'already_processed', 'failed', 'lines'}."""
    icp = icp or load_icp()
    routing = routing or load_routing()
    ran_at = clock()
    events, bad_files = load_events(events_dir or DATA / "sample_events")

    result = {"new": 0, "already_processed": 0, "failed": 0, "lines": []}

    def record_failure(step, message):
        with conn:
            _log_failure_once(conn, ran_at, step, message)
        result["failed"] += 1
        result["lines"].append(f"FAILED  {message}")

    for name, message in bad_files:
        record_failure(f"file:{name}", message)

    for event in events:
        step = f"event:{event.get('id') or 'unknown'}"
        try:
            with conn:  # one transaction per event: a lead is saved whole or not at all
                outcome, message = process_event(conn, event, icp, routing, ran_at)
        except Exception as exc:  # one bad event must not stop the batch
            outcome, message = "failed", f"{step} crashed: {type(exc).__name__}: {exc}"
        if outcome == "failed":
            record_failure(step, message)
        else:
            result[outcome] += 1
            result["lines"].append(f"{outcome.upper():<17} {message}")

    with conn:
        _log(conn, ran_at, "run_summary", "ok",
             f"new={result['new']} already_processed={result['already_processed']} failed={result['failed']}")
    return result
