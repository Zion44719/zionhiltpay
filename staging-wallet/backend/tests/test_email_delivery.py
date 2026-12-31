"""HTTP email delivery contract and safe failure behavior."""
import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.services.otp_service import _deliver_email


def configure(monkeypatch, handler):
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "resend")
    monkeypatch.setattr(settings, "APP_ENV", "staging")
    from pydantic import SecretStr
    monkeypatch.setattr(settings, "RESEND_API_KEY", SecretStr("re_disposable_test_key"))
    monkeypatch.setattr(settings, "EMAIL_FROM", "ZionhiltPay Staging <onboarding@resend.dev>")
    original = httpx.AsyncClient
    def client(**kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["timeout"] == 15.0
        return original(transport=httpx.MockTransport(handler), **kwargs)
    monkeypatch.setattr(httpx, "AsyncClient", client)


def test_resend_delivers_exact_challenge_over_https(monkeypatch, caplog):
    calls = []
    def handler(request):
        calls.append(request)
        assert str(request.url) == "https://api.resend.com/emails"
        assert request.headers["Authorization"] == "Bearer re_disposable_test_key"
        payload = json.loads(request.content)
        assert payload["to"] == ["customer@example.com"]
        assert payload["from"] == settings.EMAIL_FROM
        assert "654321" in payload["text"] and "registration" in payload["text"]
        return httpx.Response(200, json={"id": "disposable-message-id"})
    configure(monkeypatch, handler)
    asyncio.run(_deliver_email("customer@example.com", "654321", "registration"))
    assert len(calls) == 1
    assert "654321" not in caplog.text and "re_disposable_test_key" not in caplog.text


@pytest.mark.parametrize("status,payload", [(401, {"message":"654321 re_disposable_test_key"}),
    (429, {}), (500, {}), (302, {}), (200, {}), (200, []), (200, {"id": None})])
def test_resend_rejects_failures_and_invalid_acknowledgments(monkeypatch, caplog, status, payload):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json=payload)
    configure(monkeypatch, handler)
    with pytest.raises(RuntimeError, match="^Email delivery failed$"):
        asyncio.run(_deliver_email("customer@example.com", "654321", "registration"))
    assert len(calls)==1
    assert "654321" not in caplog.text and "re_disposable_test_key" not in caplog.text


def test_resend_timeout_has_no_retry_or_secret_exception(monkeypatch):
    calls=[]
    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("sensitive provider response", request=request)
    configure(monkeypatch, handler)
    with pytest.raises(RuntimeError, match="^Email delivery failed$") as error:
        asyncio.run(_deliver_email("customer@example.com", "654321", "registration"))
    assert error.value.__suppress_context__ and len(calls)==1


def test_resend_missing_credentials_makes_no_request(monkeypatch):
    def handler(request):
        pytest.fail("No request should be sent")
    configure(monkeypatch, handler)
    from pydantic import SecretStr
    monkeypatch.setattr(settings, "RESEND_API_KEY", SecretStr(""))
    with pytest.raises(RuntimeError, match="not configured"):
        asyncio.run(_deliver_email("customer@example.com", "654321", "registration"))


@pytest.mark.parametrize("provider_status", [401, 429, 500])
def test_resend_rejection_rolls_back_signup(api, monkeypatch, provider_status):
    from sqlalchemy import select
    from sqlalchemy.orm import Session
    from app.models.user import User
    from app.models.otp import OTPCode
    from app.services import otp_service
    configure(monkeypatch, lambda request: httpx.Response(provider_status, json={"message":"not delivered"}))
    monkeypatch.setattr(otp_service, "_deliver_email", _deliver_email)
    response=api[0].post('/api/auth/register', json={"full_name":"Email Test", "email":"emailtest@example.com",
        "phone_number":"+2348012345699", "password":"StrongPass123", "preferred_otp_channel":"email",
        'username':'emailtest', 'id_type':'national_id', 'id_number':'12345678901', 'consent_id_processing':True})
    assert response.status_code==503
    with Session(api[1]) as session:
        assert session.execute(select(User)).scalars().all()==[]
        assert session.execute(select(OTPCode)).scalars().all()==[]
