from types import SimpleNamespace

import pytest

from lead_router import draft
from lead_router.draft import CallLimitError, DraftError

from .helpers import Recorder, lead_by_event, processed_db


class FakeClient:
    """Stands in for anthropic.Anthropic: returns canned replies and counts calls."""

    def __init__(self, text="Subject: Your demo request\n\nHi there,\n\nRiley", stop_reason="end_turn", error=None):
        self.calls, self.prompts = 0, []
        self.text, self.stop_reason, self.error = text, stop_reason, error
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls += 1
        self.prompts.append(kwargs["messages"][0]["content"])
        assert kwargs["max_tokens"] == draft.MAX_TOKENS
        if self.error:
            raise self.error
        return SimpleNamespace(stop_reason=self.stop_reason,
                               content=[SimpleNamespace(type="text", text=self.text)])


@pytest.fixture
def conn():
    return processed_db()


def approvals_rows(conn):
    return conn.execute("SELECT * FROM approvals ORDER BY id").fetchall()


def test_drafts_hot_and_warm_leads_only_and_saves_them_pending(conn):
    client, post = FakeClient(), Recorder()
    result = draft.draft_all(conn, client=client, post=post, out=lambda *_: None)
    assert result == {"drafted": 5, "failed": 0} and client.calls == 5
    rows = approvals_rows(conn)
    assert {r["status"] for r in rows} == {"pending"}
    nurture = lead_by_event(conn, "evt_2002")  # figma.com scored nurture
    assert nurture["band"] == "nurture" and nurture["id"] not in {r["lead_id"] for r in rows}
    assert len(post.messages) == 5 and all("waiting for approval" in m for m in post.messages)


def test_rerun_does_not_draft_or_call_again(conn):
    client = FakeClient()
    draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    assert client.calls == 5 and len(approvals_rows(conn)) == 5


def test_cut_off_reply_is_a_failure_and_nothing_is_saved(conn):
    client = FakeClient(stop_reason="max_tokens")
    result = draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    assert result == {"drafted": 0, "failed": 5} and approvals_rows(conn) == []
    detail = conn.execute("SELECT detail FROM runs_log WHERE step = 'draft:evt_2007'").fetchone()["detail"]
    assert "cut off" in detail


def test_two_call_cap_per_lead(conn):
    lead = lead_by_event(conn, "evt_2007")
    client = FakeClient(stop_reason="max_tokens")
    for _ in range(2):
        with pytest.raises(DraftError, match="cut off"):
            draft.draft_for_lead(conn, lead, client)
    with pytest.raises(CallLimitError):
        draft.draft_for_lead(conn, lead, client)
    assert client.calls == 2 and draft.calls_used(conn, "evt_2007") == 2


def test_cap_holds_across_runs_and_failure_is_logged_once(conn):
    client = FakeClient(stop_reason="max_tokens")
    for _ in range(4):
        draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    assert client.calls == 10  # 5 leads x 2 calls, never more
    failed = conn.execute("SELECT COUNT(*) FROM runs_log WHERE step='draft:evt_2007' AND status='failed'").fetchone()[0]
    assert failed == 2  # "cut off" once, then "already used 2 calls" once


def test_sdk_error_text_is_not_logged(conn):
    client = FakeClient(error=RuntimeError("secret-ish details from the SDK"))
    draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    details = [r["detail"] for r in conn.execute("SELECT detail FROM runs_log WHERE status='failed'")]
    assert details and not any("secret-ish" in d for d in details)
    assert "Claude call failed (RuntimeError)" in details[-1]


def test_prompt_has_company_facts_but_no_email(conn):
    client = FakeClient()
    draft.draft_all(conn, client=client, post=Recorder(), out=lambda *_: None)
    prompt = next(p for p in client.prompts if "Retool" in p)
    assert "Riley Park" in prompt and "@" not in prompt


def test_without_a_key_a_labeled_sample_is_saved_and_claude_is_not_called(conn):
    draft.draft_all(conn, post=Recorder(), out=lambda *_: None)
    rows = approvals_rows(conn)
    assert len(rows) == 5 and all(r["draft"].startswith(draft.SAMPLE_LABEL) for r in rows)
    assert conn.execute("SELECT COUNT(*) FROM runs_log WHERE step LIKE 'claude call %'").fetchone()[0] == 0
