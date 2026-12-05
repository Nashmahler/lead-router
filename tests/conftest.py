"""Test safety: no test can reach the network, and real Salesforce credentials can't leak in."""
import socket

import pytest

SALESFORCE_VARS = [
    "SALESFORCE_INSTANCE_URL", "SALESFORCE_CLIENT_ID", "SALESFORCE_CLIENT_SECRET", "SALESFORCE_API_VERSION",
    "LEADROUTER_API_KEY", "LEADROUTER_SLACK_WEBHOOK",  # Claude and Slack too
]


@pytest.fixture(autouse=True)
def no_network_and_no_real_credentials(monkeypatch):
    def blocked(*args, **kwargs):
        raise RuntimeError("Network access is blocked in tests. Inject a fake HTTP session instead.")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    for name in SALESFORCE_VARS:
        monkeypatch.delenv(name, raising=False)
