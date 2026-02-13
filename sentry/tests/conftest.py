import pytest


@pytest.fixture
def capture_envelopes(monkeypatch):
    """Fixture to capture envelopes sent by transport."""
    envelopes = []
    
    def fake_send(self, envelope):
        envelopes.append(envelope)
    
    from sentry_sdk.transport import HttpTransport
    monkeypatch.setattr(HttpTransport, "_send_request", fake_send)
    
    return envelopes
