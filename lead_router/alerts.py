"""Failure alerts, once per failure.

send_alert posts to Slack (or prints to stderr when no webhook is set) and returns True
only if the alert was delivered, so callers only mark a failure as alerted when someone
could have seen it.

alert_new_failures sweeps runs_log for failed rows that were never alerted, alerts each
one, and marks it alerted=1. A failure that repeats on a later run isn't logged again
(see pipeline._log_failure_once and salesforce.fail_once), so it is never alerted twice.
If Slack is down, the row stays alerted=0 and the next run tries again.
"""
import sys

from . import slack


def send_alert(message, stream=None):
    try:
        if slack.is_configured():
            return slack.post(f":rotating_light: {slack.escape(message)}")
        print(f"ALERT: {message}", file=stream or sys.stderr)
        (stream or sys.stderr).flush()
        return True
    except (slack.SlackError, OSError) as exc:
        print(f"warning: alert not delivered: {exc}", file=sys.stderr)
        return False


def alert_new_failures(conn, alert=send_alert):
    """Alert every failed runs_log row with alerted=0. Returns how many alerts were delivered."""
    rows = conn.execute(
        "SELECT id, step, detail FROM runs_log WHERE status = 'failed' AND alerted = 0 ORDER BY id"
    ).fetchall()
    delivered = 0
    for row in rows:
        if alert(f"Step failed ({row['step']}): {row['detail']}"):
            with conn:
                conn.execute("UPDATE runs_log SET alerted = 1 WHERE id = ?", (row["id"],))
            delivered += 1
    return delivered
