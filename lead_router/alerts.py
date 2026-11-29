"""Alerts. For now an alert is a line on stderr; Session 3 swaps in Slack behind the same function.

send_alert returns True only if the alert was actually delivered, so callers only mark a
failure as alerted when someone could have seen it.
"""
import sys


def send_alert(message, stream=None):
    stream = stream or sys.stderr
    try:
        print(f"ALERT: {message}", file=stream)
        stream.flush()
    except OSError:
        return False
    return True
