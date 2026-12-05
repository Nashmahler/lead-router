from lead_router.db import connect, load_accounts
from lead_router.pipeline import run

CLOCK = lambda: "2026-11-30T20:00:00+00:00"  # noqa: E731


def processed_db():
    """In-memory database with the sample events scored and routed (no drafts yet)."""
    conn = connect(":memory:")
    load_accounts(conn)
    run(conn, clock=CLOCK)
    return conn


def lead_by_event(conn, event_id):
    return conn.execute("SELECT * FROM leads WHERE event_id = ?", (event_id,)).fetchone()


class Recorder:
    """A stand-in for slack.post that records messages instead of sending them."""

    def __init__(self, fail=None):
        self.messages, self.fail = [], fail

    def __call__(self, text, **kwargs):
        if self.fail:
            raise self.fail
        self.messages.append(text)
        return True
