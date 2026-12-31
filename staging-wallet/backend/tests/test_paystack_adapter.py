import asyncio
import hashlib
import hmac
import json
from types import SimpleNamespace
import uuid

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import settings, Settings
from app.services.paystack import PaystackGateway, ProviderError, ProviderNotFound, ProviderPayoutBlocked, verify_webhook


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_MODE", "test")
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", SecretStr("sk_test_fake_key"))
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr(""))


def invoke(handler, call):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await call(PaystackGateway(client))
    return asyncio.run(run())


def test_initialization_passes_integer_minor_units_and_persisted_reference(configured):
    payment = SimpleNamespace(id=uuid.uuid4(), amount_minor=12345, currency="NGN", provider_reference="zhp-" + uuid.uuid4().hex)

    def handler(request):
        assert request.url.host == "api.paystack.co"
        assert request.headers["authorization"] == "Bearer sk_test_fake_key"
        data = json.loads(request.content)
        assert data["amount"] == 12345
        assert data["reference"] == payment.provider_reference
        assert "payment_id=" + str(payment.id) in data["callback_url"]
        assert json.loads(data["metadata"])["payment_id"] == str(payment.id)
        return httpx.Response(200, json={"status": True, "data": {"reference": payment.provider_reference,
            "authorization_url": "https://checkout.paystack.com/test-code"}})

    assert invoke(handler, lambda gateway: gateway.initialize(payment, "one@example.com")) == "https://checkout.paystack.com/test-code"


def test_transfer_initiation_uses_same_reference_and_no_implicit_retry(configured):
    payment = SimpleNamespace(amount_minor=5000, currency="NGN", provider_reference="zhp-" + uuid.uuid4().hex)
    calls = []

    def handler(request):
        calls.append(1)
        data = json.loads(request.content)
        assert data == {"source": "balance", "amount": 5000, "currency": "NGN", "reference": payment.provider_reference,
                        "recipient": "RCP_confirmed", "reason": "ZionhiltPay withdrawal"}
        raise httpx.ReadTimeout("timeout after possible acceptance")

    with pytest.raises(ProviderError, match="provider_unavailable"):
        invoke(handler, lambda gateway: gateway.submit_transfer(payment, "RCP_confirmed"))
    assert len(calls) == 1


def test_verify_expands_recipient_ids_before_identity_matching(configured):
    def handler(request):
        if request.url.path == "/transfer/verify/known-ref":
            return httpx.Response(200, json={"status": True, "data": {"recipient": 42, "status": "success"}})
        assert request.url.path == "/transferrecipient/42"
        return httpx.Response(200, json={"status": True, "data": {"recipient_code": "RCP_confirmed"}})
    assert invoke(handler, lambda gateway: gateway.verify("withdraw", "known-ref"))["recipient"]["recipient_code"] == "RCP_confirmed"


def test_recipient_creation_binds_the_resolved_account_name_and_bank(configured):
    def handler(request):
        if request.url.path == "/bank/resolve":
            assert request.url.params["account_number"] == "0123456789"
            return httpx.Response(200, json={"status": True, "data": {"account_number": "0123456789", "account_name": "Confirmed Name"}})
        data = json.loads(request.content)
        assert data["name"] == "Confirmed Name"
        assert data["type"] == "nuban"
        return httpx.Response(200, json={"status": True, "data": {"domain": "test", "currency": "NGN", "type": "nuban",
            "active": True, "recipient_code": "RCP_confirmed", "details": {"account_number": "0123456789", "bank_code": "058"}}})
    assert invoke(handler, lambda gateway: gateway.create_recipient("0123456789", "058")) == ("RCP_confirmed", "Confirmed Name")


@pytest.mark.parametrize("status,message,exception", [(404, "Transfer not found", ProviderNotFound),
    (404, "not found", ProviderError),
    (400, "Transaction reference not found", ProviderNotFound), (401, "Invalid key", ProviderError),
    (400, "Transaction reference not found.", ProviderNotFound),
    (400, "Transfer reference not found.", ProviderNotFound),
    (400, "An unrelated resource was not found.", ProviderError),
    (500, "temporarily unavailable", ProviderError)])
def test_not_found_is_distinct_from_ambiguous_provider_failure(configured, status, message, exception):
    with pytest.raises(exception):
        invoke(lambda request: httpx.Response(status, json={"status": False, "message": message}),
               lambda gateway: gateway.verify("deposit", "known-ref"))


@pytest.mark.parametrize("method,path,status,message,exception", [
    ("POST", "/transfer", 400, "You cannot initiate third party payouts as a starter business", ProviderPayoutBlocked),
    ("POST", "/transfer", 400, "You cannot initiate third party payouts as a starter business.", ProviderPayoutBlocked),
    ("GET", "/transfer/verify/ref", 400, "You cannot initiate third party payouts as a starter business", ProviderError),
    ("POST", "/transfer", 500, "You cannot initiate third party payouts as a starter business", ProviderError),
    ("POST", "/transfer", 400, "Your balance is not enough to fulfill this request", ProviderError),
])
def test_only_explicit_submission_rejection_is_a_known_payout_block(configured, method, path, status, message, exception):
    with pytest.raises(exception) as caught:
        invoke(lambda request: httpx.Response(status, json={"status": False, "message": message}),
               lambda gateway: gateway.request(method, path))
    assert type(caught.value) is exception


def test_settlement_pagination_collects_all_pages(configured):
    calls = []
    def handler(request):
        page = int(request.url.params["page"])
        calls.append(page)
        return httpx.Response(200, json={"status": True, "data": [{"id": page}], "meta": {"pageCount": 2, "total": 2}})
    result = invoke(handler, lambda gateway: gateway.settlement_items("123"))
    assert result == [{"id": 1}, {"id": 2}]
    assert calls == [1, 2]


def test_partial_pagination_is_not_reported_as_success(configured):
    def handler(request):
        return httpx.Response(200, json={"status": True, "data": [{"id": 1}], "meta": {"pageCount": 1, "total": 2}})
    with pytest.raises(ProviderError, match="incomplete_pagination"):
        invoke(handler, lambda gateway: gateway.settlement_items("123"))


def test_banks_follow_cursor_pagination(configured):
    def handler(request):
        second = "next" in request.url.params
        return httpx.Response(200, json={"status": True, "data": [{"name": "Bank", "code": "059" if second else "058", "active": True, "type": "nuban"}],
            "meta": {"next": None if second else "cursor-two"}})
    assert [bank["code"] for bank in invoke(handler, lambda gateway: gateway.banks())] == ["058", "059"]


def test_webhook_new_signature_checks_raw_bytes_timestamp_and_multiple_keys(configured, monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_fake"))
    raw = b'{ "event": "ping" }'
    digest = hmac.new(b"whsec_fake", b"1000." + raw, hashlib.sha512).hexdigest()
    headers = {"paystack-signature": f"t=1000,v1=whk_old:invalid,v1=whk_current:{digest}"}
    assert verify_webhook(raw, headers, now=1000)
    assert not verify_webhook(raw.replace(b" ", b""), headers, now=1000)
    assert not verify_webhook(raw, headers, now=1301)
    assert not verify_webhook(raw, headers, now=699)


def test_configured_signing_secret_prevents_legacy_downgrade(configured, monkeypatch):
    raw = b'{"event":"ping"}'
    signature = hmac.new(b"sk_test_fake_key", raw, hashlib.sha512).hexdigest()
    assert verify_webhook(raw, {"x-paystack-signature": signature})
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_fake"))
    assert not verify_webhook(raw, {"x-paystack-signature": signature})


@pytest.mark.parametrize("header", ["t=1000,v1=whk_id:é", "t=²,v1=whk_id:bad", "t=" + "9" * 5000 + ",v1=whk_id:bad"])
def test_malformed_webhook_headers_are_rejected_without_exceptions(configured, monkeypatch, header):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_fake"))
    assert not verify_webhook(b"{}", {"paystack-signature": header}, now=1000)


@pytest.mark.parametrize("url", ["http://checkout.paystack.com/x", "https://checkout.paystack.com.evil.example/x", "https://evil.example/x"])
def test_checkout_url_is_restricted_to_paystack(configured, url):
    payment = SimpleNamespace(id=uuid.uuid4(), amount_minor=10000, currency="NGN", provider_reference="known-ref")
    with pytest.raises(ProviderError):
        invoke(lambda request: httpx.Response(200, json={"status": True, "data": {"reference": "known-ref", "authorization_url": url}}),
               lambda gateway: gateway.initialize(payment, "one@example.com"))


def test_startup_refuses_mock_production_and_wrong_mode_credentials():
    with pytest.raises(ValueError):
        Settings(APP_ENV="production", DEBUG=False, JWT_SECRET_KEY="private-key", PAYMENT_PROVIDER="mock").validate_payments()
    with pytest.raises(ValueError):
        Settings(PAYMENT_PROVIDER="paystack", PAYSTACK_MODE="live", PAYSTACK_SECRET_KEY="sk_test_fake").validate_payments()


@pytest.mark.parametrize("key,accepted", [
    ("rk_test_fake_key", True), ("sk_test_fake_key", True),
    ("rk_live_fake_key", False), ("sk_live_fake_key", False),
    ("pk_test_fake_key", False), ("rk_test_", False), ("", False),
])
def test_backend_key_mode_guard_applies_at_startup_and_request(configured, monkeypatch, key, accepted):
    config = Settings(_env_file=None, PAYMENT_PROVIDER="paystack", PAYSTACK_MODE="test", PAYSTACK_SECRET_KEY=key)
    if accepted:
        config.validate_payments()
    else:
        with pytest.raises(ValueError):
            config.validate_payments()
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", SecretStr(key))
    calls = []

    def handler(request):
        calls.append(request)
        assert request.headers["authorization"] == "Bearer " + key
        return httpx.Response(200, json={"status": True, "data": []})

    if accepted:
        assert invoke(handler, lambda gateway: gateway.request("GET", "/bank"))["data"] == []
        assert len(calls) == 1
    else:
        with pytest.raises(ProviderError, match="provider_not_configured"):
            invoke(handler, lambda gateway: gateway.request("GET", "/bank"))
        assert not calls


def test_restricted_key_cannot_authenticate_legacy_webhooks(configured, monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", SecretStr("rk_test_fake_key"))
    raw = b'{"event":"ping"}'
    digest = hmac.new(b"rk_test_fake_key", raw, hashlib.sha512).hexdigest()
    assert not verify_webhook(raw, {"x-paystack-signature": digest})
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_fake"))
    signed = hmac.new(b"whsec_fake", b"1000." + raw, hashlib.sha512).hexdigest()
    assert verify_webhook(raw, {"paystack-signature": f"t=1000,v1=whk_test:{signed}"}, now=1000)
