"""API regressions against an isolated schema in a disposable PostgreSQL DB.

Set TEST_DATABASE_URL=postgresql://user:password@localhost:55432/postgres.
Only a unique test_auth_<uuid> schema is created/truncated/dropped.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
import sys
from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import main
from app.core.config import settings
from app.core.database import Base, get_db
from app.core.limiter import limiter
from app.core.security import create_access_token
from app.models.otp import OTPCode, OTPPurpose
from app.models.user import User
from app.models.transaction import Transaction
from app.models.account import Account, AccountType
from app.models.audit import AuditLog
from app.services.pin_service import authorize_pin
from app.services.payment_gateway import payment_gateway
from app.services import otp_service




def register(api, channel="email", suffix="one"):
    client, _, deliveries = api
    payload = {
        "full_name": "Test Customer", "email": f"{suffix}@example.com",
        "phone_number": "+2348012345678" if suffix == "one" else "+2348012345679", "password": "StrongPass123",
        "preferred_otp_channel": channel,
        'username': f'customer_{suffix}', 'id_type': 'national_id',
        'id_number': '12345678901' if suffix == 'one' else '22345678901', 'consent_id_processing': True,
    }
    response = client.post("/api/auth/register", json=payload)
    assert response.status_code == 201, response.text
    return response.json(), deliveries[-1][1]


def verify(api, challenge, code):
    return api[0].post("/api/auth/otp/verify", json={"challenge_id": challenge["challenge_id"], "code": code})


def verified_user(api):
    challenge, code = register(api)
    assert verify(api, challenge, code).status_code == 200
    login = api[0].post("/api/auth/login", json={"email": "one@example.com", "password": "StrongPass123"})
    assert login.status_code == 200, login.text
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return uuid.UUID(challenge["user_id"]), headers


def setup_pin(api):
    user_id, headers = verified_user(api)
    response = api[0].post("/api/auth/pin/set", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                           json={"pin": "5294", "confirm_pin": "5294"})
    assert response.status_code == 200, response.text
    return user_id, headers


def age_challenges(api):
    with Session(api[1]) as db:
        db.execute(update(OTPCode).values(created_at=datetime.now(timezone.utc) - timedelta(minutes=2)))
        db.commit()


@pytest.mark.parametrize("channel", ["email", "sms"])
def test_signup_verifies_only_delivered_channel(api, channel):
    challenge, code = register(api, channel)
    assert challenge["otp_channel"] == channel
    assert verify(api, challenge, code).status_code == 200
    with Session(api[1]) as db:
        user = db.get(User, uuid.UUID(challenge["user_id"]))
        assert user.email_verified == (channel == "email")
        assert user.phone_verified == (channel == "sms")
    assert verify(api, challenge, code).status_code == 400
    assert api[0].post("/api/auth/login", json={"email": "one@example.com", "password": "StrongPass123"}).status_code == 200


def test_otp_failures_persist_and_exhaust_challenge(api):
    challenge, code = register(api)
    wrong = "111111" if code != "111111" else "222222"
    for _ in range(settings.OTP_MAX_ATTEMPTS):
        assert verify(api, challenge, wrong).status_code == 400
    with Session(api[1]) as db:
        assert db.get(OTPCode, uuid.UUID(challenge["challenge_id"])).attempts == settings.OTP_MAX_ATTEMPTS
    assert verify(api, challenge, code).status_code == 400


def test_resend_cooldown_and_superseded_code(api):
    challenge, code = register(api)
    response = api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"]})
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0
    age_challenges(api)
    response = api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"]})
    assert response.status_code == 200, response.text
    replacement = response.json()
    assert replacement["challenge_id"] != challenge["challenge_id"]
    assert len(api[2]) == 2
    assert verify(api, challenge, code).status_code == 400
    assert verify(api, replacement, api[2][-1][1]).status_code == 200


def test_expired_challenge_and_unknown_challenge_are_rejected(api):
    challenge, code = register(api)
    with Session(api[1]) as db:
        db.execute(update(OTPCode).values(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        db.commit()
    assert verify(api, challenge, code).status_code == 400
    assert verify(api, {"challenge_id": str(uuid.uuid4())}, code).status_code == 400


def test_challenge_cannot_be_retargeted_or_used_for_another_purpose(api):
    challenge, code = register(api)
    for extra in [{"email": "other@example.com"}, {"purpose": "pin_reset"}, {"code": "１２３４５６"}]:
        response = api[0].post("/api/auth/otp/verify", json={"challenge_id": challenge["challenge_id"], "code": code, **extra})
        assert response.status_code == 422
    response = api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"], "channel": "sms"})
    assert response.status_code == 422


def test_unverified_login_resumes_existing_challenge_without_sending(api):
    challenge, _ = register(api)
    response = api[0].post("/api/auth/login", json={"email": "one@example.com", "password": "StrongPass123"})
    assert response.status_code == 403
    assert response.json()["detail"]["challenge_id"] == challenge["challenge_id"]
    assert len(api[2]) == 1
    assert api[0].post("/api/auth/login", json={"email": "one@example.com", "password": "WrongPass123"}).status_code == 401


def test_same_challenge_can_only_verify_once_under_concurrency(api):
    challenge, code = register(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: verify(api, challenge, code).status_code, range(2)))
    assert sorted(statuses) == [200, 400]


def test_resends_serialize_under_concurrency(api):
    challenge, _ = register(api)
    age_challenges(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"]}).status_code, range(2)))
    assert sorted(statuses) == [200, 429]
    assert len(api[2]) == 2


def test_initial_pin_cannot_overwrite_existing_pin(api):
    _, headers = setup_pin(api)
    assert api[0].post("/api/auth/pin/set", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                       json={"pin": "6382", "confirm_pin": "6382"}).status_code == 409
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 200


def test_pin_change_requires_current_pin(api):
    _, headers = setup_pin(api)
    payload = {"pin": "6382", "confirm_pin": "6382"}
    assert api[0].post("/api/auth/pin/change", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json=payload).status_code == 422
    assert api[0].post("/api/auth/pin/change", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={**payload, "current_pin": "9999"}).status_code == 400
    assert api[0].post("/api/auth/pin/change", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={**payload, "current_pin": "5294"}).status_code == 200
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "6382"}).status_code == 200
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 400


def test_pin_failures_are_shared_by_payment_and_pin_routes(api):
    user_id, headers = setup_pin(api)
    transfer = {"pin": "9999", "amount": 10, "recipient_identifier": "missing@example.com"}
    withdrawal = {"pin": "9999", "amount": 10, "bank_account_number": "0123456789", "bank_code": "058"}
    assert api[0].post("/api/wallet/transfer", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json=transfer).status_code == 400
    assert api[0].post("/api/wallet/withdraw", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json=withdrawal).status_code == 400
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "9999"}).status_code == 423
    for route, payload in [("/api/wallet/transfer", transfer), ("/api/wallet/withdraw", withdrawal)]:
        assert api[0].post(route, headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={**payload, "pin": "5294"}).status_code == 423
    assert api[0].post("/api/auth/pin/change", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                       json={"pin": "6382", "confirm_pin": "6382", "current_pin": "5294"}).status_code == 423
    with Session(api[1]) as db:
        user = db.get(User, user_id)
        assert user.pin_failed_attempts == settings.PIN_MAX_FAILED_ATTEMPTS
        assert user.pin_locked_until > datetime.now(timezone.utc)
        assert db.execute(select(Transaction)).scalars().all() == []


def test_pin_failures_serialize_under_concurrency(api):
    user_id, headers = setup_pin(api)
    with ThreadPoolExecutor(max_workers=3) as pool:
        statuses = list(pool.map(lambda _: api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "9999"}).status_code, range(3)))
    assert sorted(statuses) == [400, 400, 423]
    with Session(api[1]) as db:
        assert db.get(User, user_id).pin_failed_attempts == 3


def test_expired_pin_lock_starts_new_attempt_window(api):
    user_id, headers = setup_pin(api)
    with Session(api[1]) as db:
        user = db.get(User, user_id)
        user.pin_failed_attempts = 3
        user.pin_locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "9999"}).status_code == 400
    with Session(api[1]) as db:
        assert db.get(User, user_id).pin_failed_attempts == 1
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 200
    with Session(api[1]) as db:
        user = db.get(User, user_id)
        assert user.pin_failed_attempts == 0
        assert user.pin_locked_until is None


@pytest.mark.parametrize("pin", ["1111", "12345", "１２３４", "123", "5294000"])
def test_new_pin_validation(api, pin):
    _, headers = verified_user(api)
    assert api[0].post("/api/auth/pin/set", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": pin, "confirm_pin": pin}).status_code == 422


def test_unverified_account_cannot_set_pin(api):
    challenge, _ = register(api)
    token = create_access_token(challenge["user_id"], "user")
    response = api[0].post("/api/auth/pin/set", headers={"Authorization": f"Bearer {token}"},
                           json={"pin": "5294", "confirm_pin": "5294"})
    assert response.status_code == 403


def test_pin_endpoint_rate_limit(api, monkeypatch):
    _, headers = setup_pin(api)
    monkeypatch.setattr(limiter, "enabled", True)
    for _ in range(10):
        assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 200
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 429


def test_failed_resend_delivery_preserves_previous_challenge(api, monkeypatch):
    challenge, code = register(api)
    age_challenges(api)

    async def unavailable(*args):
        raise RuntimeError("provider failure")

    monkeypatch.setattr(otp_service, "_deliver_email", unavailable)
    response = api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"]})
    assert response.status_code == 503
    assert verify(api, challenge, code).status_code == 200


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_production_console_delivery_is_rejected_without_logging_codes(monkeypatch, caplog, environment):
    monkeypatch.setattr(settings, "APP_ENV", environment)
    monkeypatch.setattr(settings, "EMAIL_PROVIDER", "console")
    monkeypatch.setattr(settings, "SMS_PROVIDER", "console")
    for send, target in [(otp_service._deliver_email, "one@example.com"), (otp_service._deliver_sms, "+2348012345678")]:
        with pytest.raises(RuntimeError):
            asyncio.run(send(target, "987654", "registration"))
    assert "987654" not in caplog.text


def test_authorized_transfer_and_withdrawal_still_complete(api, monkeypatch):
    user_id, headers = setup_pin(api)
    recipient, code = register(api, suffix="two")
    assert verify(api, recipient, code).status_code == 200
    monkeypatch.setattr(payment_gateway, "success_rate", 1)
    monkeypatch.setattr(payment_gateway, "latency_ms", 0)
    assert api[0].post("/api/wallet/deposit", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"amount": 1000}).status_code == 201
    # A successful authorized transaction must clear a preceding failure.
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "9999"}).status_code == 400
    sent = api[0].post("/api/wallet/transfer", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                       json={"pin": "5294", "amount": 100, "recipient_identifier": "two@example.com"})
    assert sent.status_code == 201, sent.text
    assert sent.json()["status"] == "completed"
    withdrawn = api[0].post("/api/wallet/withdraw", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                            json={"pin": "5294", "amount": 50, "bank_account_number": "0123456789", "bank_code": "058"})
    assert withdrawn.status_code == 201, withdrawn.text
    with Session(api[1]) as db:
        assert db.get(User, user_id).pin_failed_attempts == 0
        wallet = db.execute(select(Account).where(Account.user_id == user_id, Account.account_type == AccountType.user_wallet)).scalar_one()
        assert float(wallet.balance) == 823.50


def test_failed_initial_delivery_rolls_back_signup_and_allows_retry(api, monkeypatch):
    original = otp_service._deliver_email

    async def unavailable(*args):
        raise RuntimeError("provider failure")

    monkeypatch.setattr(otp_service, "_deliver_email", unavailable)
    payload = {"full_name": "Customer", "email": "one@example.com", "phone_number": "+2348012345678", "password": "StrongPass123",
               'username':'customer_one', 'id_type':'national_id', 'id_number':'12345678901', 'consent_id_processing':True}
    assert api[0].post("/api/auth/register", json=payload).status_code == 503
    with Session(api[1]) as db:
        assert db.execute(select(User)).scalars().all() == []
        assert db.execute(select(OTPCode)).scalars().all() == []
    monkeypatch.setattr(otp_service, "_deliver_email", original)
    assert api[0].post("/api/auth/register", json=payload).status_code == 201


def test_initial_pin_setup_serializes_under_concurrency(api):
    _, headers = verified_user(api)
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda pin: api[0].post("/api/auth/pin/set", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                             json={"pin": pin, "confirm_pin": pin}).status_code, ["5294", "6382"]))
    assert sorted(statuses) == [200, 409]


def test_mismatched_confirmation_does_not_change_existing_pin(api):
    _, headers = setup_pin(api)
    response = api[0].post("/api/auth/pin/change", headers={**headers, "Idempotency-Key": str(uuid.uuid4())},
                           json={"pin": "6382", "confirm_pin": "7462", "current_pin": "5294"})
    assert response.status_code == 400
    assert api[0].post("/api/auth/pin/verify", headers={**headers, "Idempotency-Key": str(uuid.uuid4())}, json={"pin": "5294"}).status_code == 200


def test_verified_account_cannot_resend_signup_codes(api):
    challenge, code = register(api)
    assert verify(api, challenge, code).status_code == 200
    age_challenges(api)
    assert api[0].post("/api/auth/otp/resend", json={"challenge_id": challenge["challenge_id"]}).status_code == 400


def test_custom_otp_length_is_exposed_and_usable(api, monkeypatch):
    monkeypatch.setattr(settings, "OTP_LENGTH", 8)
    challenge, code = register(api)
    assert len(code) == challenge["code_length"] == 8
    assert verify(api, challenge, code).status_code == 200


def test_pin_lock_allows_other_transactions_to_reference_user(api, database):
    user_id, _ = setup_pin(api)

    async def check():
        sessions = async_sessionmaker(database[1], expire_on_commit=False)
        async with sessions() as session:
            await authorize_pin(session, user_id, "5294")
            # A separate transaction may reference a customer while their PIN
            # state is locked. FOR UPDATE would block the FK check here.
            with Session(api[1]) as other:
                other.execute(text("SET LOCAL lock_timeout = '500ms'"))
                other.add(AuditLog(actor_user_id=user_id, action="TEST_REFERENCE", details={}))
                other.commit()
            await session.rollback()

    asyncio.run(check())
