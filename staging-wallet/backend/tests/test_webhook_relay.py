import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.core.config import settings
from scripts.webhook_relay import app, WEBHOOK_PATH


@pytest.fixture
def relay(monkeypatch):
    monkeypatch.setattr(settings, "APP_ENV", "development")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "paystack")
    monkeypatch.setattr(settings, "PAYSTACK_MODE", "test")
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", SecretStr("rk_test_fake"))
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_fake"))
    calls = []
    class Upstream:
        async def post(self, url, *, content, headers):
            calls.append((url, content, headers))
            return httpx.Response(401, json={"detail": "Invalid webhook signature"})
    with TestClient(app) as client:
        app.state.upstream = Upstream()
        yield client, calls


def test_relay_preserves_signed_raw_bytes_and_rejects_unrelated_headers(relay):
    client, calls = relay
    raw = b'{ "event": "ping", "data": {"amount":1.50} }'
    response = client.post(WEBHOOK_PATH, content=raw, headers={
        "paystack-signature": "t=1000,v1=whk_test:fake", "authorization": "Bearer private",
        "content-type": "application/json", "x-forwarded-for": "untrusted"})
    assert response.status_code == 401
    assert calls == [("http://127.0.0.1:8000" + WEBHOOK_PATH, raw,
                     {"content-type": "application/json", "paystack-signature": "t=1000,v1=whk_test:fake"})]


@pytest.mark.parametrize("path", ["/", "/docs", "/openapi.json", "/api/health", "/api/wallet/balance", WEBHOOK_PATH + "/"])
def test_relay_exposes_no_other_api_routes_or_redirects(relay, path):
    client, calls = relay
    assert client.get(path, follow_redirects=False).status_code == 404
    assert client.post(path, follow_redirects=False).status_code == 404
    assert not calls


def test_relay_limits_body_before_forwarding_and_fails_closed(relay):
    client, calls = relay
    assert client.post(WEBHOOK_PATH, content=b"x" * (1024 * 1024 + 1)).status_code == 413
    assert not calls
    class Unavailable:
        async def post(self, *args, **kwargs):raise httpx.ReadTimeout("unavailable")
    app.state.upstream = Unavailable()
    assert client.post(WEBHOOK_PATH, content=b"{}").status_code == 503


def test_relay_requires_a_signing_secret(relay, monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr(""))
    with pytest.raises(ValueError, match="signing secret"):
        with TestClient(app):pass
