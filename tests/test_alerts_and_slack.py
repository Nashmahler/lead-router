import io

import pytest
import requests

from lead_router import alerts, slack

from .helpers import processed_db


def test_each_failure_is_alerted_once():
    conn, sent = processed_db(), []
    assert alerts.alert_new_failures(conn, alert=lambda m: sent.append(m) or True) == 2
    assert alerts.alert_new_failures(conn, alert=lambda m: sent.append(m) or True) == 0
    assert len(sent) == 2 and "evt_2005" in sent[0]


def test_undelivered_alert_is_retried_next_time():
    conn = processed_db()
    assert alerts.alert_new_failures(conn, alert=lambda m: False) == 0
    assert alerts.alert_new_failures(conn, alert=lambda m: True) == 2


def test_without_webhook_alert_goes_to_stderr():
    stream = io.StringIO()
    assert alerts.send_alert("boom", stream=stream) is True
    assert "ALERT: boom" in stream.getvalue()


class FakeSession:
    def __init__(self, status=200, error=None):
        self.status, self.error, self.posts = status, error, []

    def post(self, url, json, timeout):
        if self.error:
            raise self.error
        self.posts.append(json)
        return type("R", (), {"ok": self.status < 400, "status_code": self.status})()


SECRET_URL = "https://hooks.slack.com/services/T000/B000/SECRETPART"


def test_post_uses_the_webhook(monkeypatch):
    monkeypatch.setenv(slack.WEBHOOK_VAR, SECRET_URL)
    session = FakeSession()
    assert slack.post("hello", session=session) is True
    assert session.posts == [{"text": "hello"}]


@pytest.mark.parametrize("session", [FakeSession(status=500),
                                     FakeSession(error=requests.ConnectionError(f"failed to reach {SECRET_URL}"))])
def test_errors_never_contain_the_webhook_url(monkeypatch, session):
    monkeypatch.setenv(slack.WEBHOOK_VAR, SECRET_URL)
    with pytest.raises(slack.SlackError) as info:
        slack.post("hello", session=session)
    assert "SECRETPART" not in str(info.value)


def test_without_webhook_messages_print_to_console():
    out = io.StringIO()
    assert slack.post("hello", stream=out) is False
    assert "hello" in out.getvalue()


def test_text_we_did_not_write_is_escaped():
    assert slack.escape("<!channel> & co") == "&lt;!channel&gt; &amp; co"
