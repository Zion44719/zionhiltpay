import asyncio
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
import hashlib
import hmac
import json
import time
import uuid

import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.account import Account, AccountType
from app.models.payment import Beneficiary, PaymentIntent, PaymentEvent, ReconciliationIssue, SettlementReport, ReconciliationRun
from app.models.transaction import Transaction, TransactionType, TransactionStatus, LedgerEntry
from app.models.user import User, UserRole
from app.services.payment_worker import PaymentWorker, utcnow
from app.services.paystack import ProviderError, ProviderNotFound, ProviderPayoutBlocked
from app.services.reconciliation import SettlementReconciler
from app.services.ledger import LedgerService, get_or_create_account
from test_wallet_safety import wallet, balance, reconcile, transfer_payload


class FakePaystack:
    """Remote state intentionally survives worker instances/restarts."""
    def __init__(self):
        self.remote = {}
        self.posts = []
        self.verify_calls = []
        self.fail_after_accept = False
        self.headers, self.items = [], {}

    async def verify(self, operation, reference):
        self.verify_calls.append(reference)
        if reference not in self.remote: raise ProviderNotFound("reference_not_found")
        return deepcopy(self.remote[reference])

    def data(self, payment, status):
        return {"reference": payment.provider_reference, "amount": payment.amount_minor,
                "currency": "NGN", "domain": "test", "status": status, "fees": 100, "fee_charged": 100,
                "recipient": {"recipient_code": payment.recipient_code}}

    async def initialize(self, payment, email):
        self.posts.append(("deposit", payment.provider_reference))
        self.remote.setdefault(payment.provider_reference, self.data(payment, "pending"))
        if self.fail_after_accept:
            self.fail_after_accept = False
            raise ProviderError("provider_unavailable")
        return "https://checkout.paystack.com/test-session"

    async def submit_transfer(self, payment, recipient_code):
        self.posts.append(("withdraw", payment.provider_reference))
        self.remote.setdefault(payment.provider_reference, self.data(payment, "pending"))
        if self.fail_after_accept:
            self.fail_after_accept = False
            raise ProviderError("provider_unavailable")
        return self.remote[payment.provider_reference]

    async def settlements(self, start, end): return deepcopy(self.headers)
    async def settlement_items(self, settlement_id): return deepcopy(self.items[settlement_id])
    async def banks(self): return [{"name": "Test bank", "code": "058"}]
    async def create_recipient(self, number, bank): return "RCP_confirmed", "Confirmed Customer"


@pytest.fixture
def real(wallet, database, monkeypatch):
    wallet["fund"](1000)
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "paystack")
    monkeypatch.setattr(settings, "PAYSTACK_MODE", "test")
    monkeypatch.setattr(settings, "PAYSTACK_SECRET_KEY", SecretStr("sk_test_only_for_unit_tests"))
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr(""))
    gateway = FakePaystack()
    sessions = async_sessionmaker(database[1], expire_on_commit=False, autoflush=False)
    with Session(wallet["api"][1]) as db:
        beneficiary = Beneficiary(user_id=wallet["users"][0], mode="test", fingerprint="test-fingerprint",
            recipient_code="RCP_confirmed", account_name="Confirmed Customer", account_last4="6789", bank_code="058")
        db.add(beneficiary)
        db.commit()
        beneficiary_id = str(beneficiary.id)
        db.get(User, wallet["users"][2]).role = UserRole.admin
        db.commit()

    def queued(operation="withdraw", amount=100, key=None):
        payload = {"amount": amount}
        if operation == "withdraw": payload.update(pin="5294", beneficiary_id=beneficiary_id)
        response = wallet["send"](operation, payload, key=key)
        assert response.status_code == 202, response.text
        return response.json()

    def step(payment):
        return asyncio.run(PaymentWorker(sessions, gateway).process_one(uuid.UUID(payment["payment_id"])))

    def snapshot(payment):
        with Session(wallet["api"][1]) as db:
            return db.get(PaymentIntent, uuid.UUID(payment["payment_id"]))

    return {**wallet, "gateway": gateway, "sessions": sessions, "queue": queued,
            "step": step, "snapshot": snapshot, "beneficiary": beneficiary_id}


def check(real):
    reconcile(real)
    with Session(real["api"][1]) as db:
        for account in db.execute(select(Account)).scalars():
            assert account.reserved_balance >= 0
            if account.account_type == AccountType.user_wallet:
                assert account.reserved_balance <= account.balance
        for user_id in real["users"]:
            holds = sum(p.reserved_amount for p in db.execute(select(PaymentIntent).where(PaymentIntent.user_id == user_id)).scalars())
            account = db.execute(select(Account).where(Account.user_id == user_id, Account.account_type == AccountType.user_wallet)).scalar_one()
            assert holds == account.reserved_balance


def success(real, payment):
    real["step"](payment)
    reference = real["snapshot"](payment).provider_reference
    real["gateway"].remote[reference]["status"] = "success"
    real["step"](payment)
    return reference


def test_accepted_withdrawal_is_durable_and_reserved_before_network(real):
    payment = real["queue"]()
    assert real["gateway"].posts == []
    assert balance(real) == 1000
    response = real["api"][0].get("/api/wallet/balance", headers=real["headers"][0]).json()
    assert response["wallet_balance"] == 875
    assert response["reserved_balance"] == 125
    assert response["ledger_balance"] == 1000
    # Other debits cannot spend held money.
    assert real["send"]("transfer", transfer_payload(900)).status_code == 400
    check(real)


def test_deposit_initialization_does_not_credit_before_verification(real):
    payment = real["queue"]("deposit")
    real["step"](payment)
    assert balance(real) == 1000
    assert real["snapshot"](payment).status == "awaiting_payment"
    assert real["snapshot"](payment).checkout_url.startswith("https://checkout.paystack.com/")
    check(real)


@pytest.mark.parametrize("operation", ["deposit", "withdraw"])
def test_verified_success_posts_once_across_worker_restarts(real, operation):
    payment = real["queue"](operation)
    success(real, payment)
    for _ in range(3): real["step"](payment)
    assert real["snapshot"](payment).status == "succeeded"
    assert len(real["gateway"].posts) == 1
    assert balance(real) == (1100 if operation == "deposit" else 875)
    with Session(real["api"][1]) as db:
        assert db.get(Transaction, uuid.UUID(payment["id"])).status == TransactionStatus.completed
        expense = db.execute(select(Account).where(Account.account_type == AccountType.platform_payment_expense)).scalar_one()
        assert expense.balance == -1
    check(real)


def test_timeout_after_provider_acceptance_keeps_hold_and_recovers_same_reference(real):
    real["gateway"].fail_after_accept = True
    payment = real["queue"]()
    real["step"](payment)
    stored = real["snapshot"](payment)
    assert stored.reserved_amount == 125
    assert stored.last_error == "provider_unavailable"
    reference = stored.provider_reference
    real["gateway"].remote[reference]["status"] = "success"
    real["step"](payment)
    assert real["snapshot"](payment).status == "succeeded"
    assert real["gateway"].posts == [("withdraw", reference)]
    assert balance(real) == 875
    check(real)


def blocked(real):
    async def reject(payment, recipient):
        real["gateway"].posts.append(("withdraw", payment.provider_reference))
        raise ProviderPayoutBlocked("provider_payouts_not_enabled")
    real["gateway"].submit_transfer = reject
    payment = real["queue"]()
    real["step"](payment)
    return payment


def cancel_request(real, payment, admin=True):
    return real["api"][0].post(f"/api/admin/payments/{payment['payment_id']}/cancel",
        headers=real["headers"][2 if admin else 0], json={"reason": "Provider payout approval pending"})


def test_blocked_withdrawal_stops_submission_and_preserves_rejection_reason(real):
    payment = blocked(real)
    for _ in range(2): real["step"](payment)
    stored = real["snapshot"](payment)
    assert stored.status == "blocked" and stored.last_error == "provider_payouts_not_enabled"
    assert not stored.submission_uncertain and stored.reserved_amount == 125
    assert len(real["gateway"].posts) == 1
    check(real)


def test_cancellation_releases_only_after_fresh_missing_check_and_never_resubmits(real):
    payment = blocked(real)
    assert cancel_request(real, payment, admin=False).status_code == 403
    assert cancel_request(real, payment).status_code == 202
    assert cancel_request(real, payment).json()["status"] == "cancel_requested"
    assert real["snapshot"](payment).reserved_amount == 125
    real["step"](payment)
    assert real["snapshot"](payment).status == "cancelled"
    assert real["snapshot"](payment).reserved_amount == 0
    for _ in range(2):real["step"](payment)
    assert real["snapshot"](payment).status == "cancelled"
    assert len(real["gateway"].posts) == 1
    assert balance(real) == 1000
    assert cancel_request(real, payment).json()["status"] == "cancelled"
    assert real["api"][0].post(f"/api/admin/payments/{payment['payment_id']}/retry",headers=real["headers"][2]).status_code == 409
    with Session(real["api"][1]) as db:
        assert not db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == uuid.UUID(payment["id"]))).first()
        assert db.get(Transaction, uuid.UUID(payment["id"])).status == TransactionStatus.failed
    check(real)


def test_rejection_cannot_erase_an_earlier_uncertain_acceptance(real):
    payment = real["queue"]()
    real["gateway"].fail_after_accept = True
    real["step"](payment)
    assert real["snapshot"](payment).submission_uncertain
    real["gateway"].remote.clear()  # Simulate a temporarily missing provider read.
    async def reject(payment, recipient):raise ProviderPayoutBlocked("provider_payouts_not_enabled")
    real["gateway"].submit_transfer = reject
    real["step"](payment)
    stored = real["snapshot"](payment)
    assert stored.status == "blocked" and stored.submission_uncertain
    assert cancel_request(real, payment).status_code == 409
    assert stored.reserved_amount == 125
    check(real)


def test_cancellation_provider_timeout_keeps_hold_until_confirmed_missing(real):
    payment = blocked(real)
    assert cancel_request(real, payment).status_code == 202
    verify = real["gateway"].verify
    async def timeout(*args):raise ProviderError("provider_unavailable")
    real["gateway"].verify = timeout
    real["step"](payment)
    assert real["snapshot"](payment).status == "cancel_requested"
    assert real["snapshot"](payment).reserved_amount == 125
    real["gateway"].verify = verify
    real["step"](payment)
    assert real["snapshot"](payment).status == "cancelled"
    check(real)


def test_competing_cancellation_workers_release_once(real):
    payment = blocked(real)
    assert cancel_request(real, payment).status_code == 202
    async def run():
        worker = PaymentWorker(real["sessions"], real["gateway"])
        return await asyncio.gather(worker.process_one(uuid.UUID(payment["payment_id"])),
                                    worker.process_one(uuid.UUID(payment["payment_id"])))
    results = asyncio.run(run())
    assert any(results)
    assert real["snapshot"](payment).status == "cancelled"
    assert real["snapshot"](payment).reserved_amount == 0
    assert balance(real) == 1000
    assert len(real["gateway"].posts) == 1
    check(real)


@pytest.mark.parametrize("remote_status", ["pending", "success"])
def test_cancellation_honors_an_existing_provider_transfer(real, remote_status):
    payment = blocked(real)
    assert cancel_request(real, payment).status_code == 202
    snapshot = real["snapshot"](payment)
    real["gateway"].remote[snapshot.provider_reference] = {
        "reference": snapshot.provider_reference, "amount": snapshot.amount_minor, "currency": "NGN", "domain": "test",
        "status": remote_status, "fee_charged": 0, "recipient": {"recipient_code": "RCP_confirmed"}}
    real["step"](payment)
    stored = real["snapshot"](payment)
    assert stored.status == ("pending" if remote_status == "pending" else "succeeded")
    assert stored.reserved_amount == (125 if remote_status == "pending" else 0)
    assert balance(real) == (1000 if remote_status == "pending" else 875)
    assert len(real["gateway"].posts) == 1
    check(real)


@pytest.mark.parametrize("remote_status", ["pending", "success"])
def test_late_transfer_after_cancellation_is_frozen_for_review_without_wallet_debit(real, remote_status):
    payment = blocked(real)
    cancel_request(real, payment);real["step"](payment)
    snapshot = real["snapshot"](payment)
    real["gateway"].remote[snapshot.provider_reference] = {
        "reference": snapshot.provider_reference, "amount": snapshot.amount_minor, "currency": "NGN", "domain": "test",
        "status": remote_status, "recipient": {"recipient_code": "RCP_confirmed"}, "fee_charged": 0}
    real["step"](payment)
    assert real["snapshot"](payment).last_error == "terminal_outcome_conflict"
    with Session(real["api"][1]) as db:
        assert db.get(User, real["users"][0]).is_frozen
    assert balance(real) == 1000
    assert len(real["gateway"].posts) == 1
    check(real)


def test_cancellation_refuses_active_lease_or_corrupt_reservation(real):
    payment = blocked(real)
    with Session(real["api"][1]) as db:
        p = db.get(PaymentIntent, uuid.UUID(payment["payment_id"]))
        p.lease_until, p.lease_token = utcnow() + timedelta(minutes=1), uuid.uuid4()
        db.commit()
    assert cancel_request(real, payment).status_code == 409
    with Session(real["api"][1]) as db:
        p = db.get(PaymentIntent, uuid.UUID(payment["payment_id"]))
        p.lease_until, p.lease_token = None, None
        account = db.execute(select(Account).where(Account.user_id == p.user_id,Account.account_type == AccountType.user_wallet)).scalar_one()
        account.reserved_balance = 124
        db.commit()
    assert cancel_request(real, payment).status_code == 202
    real["step"](payment)
    assert real["snapshot"](payment).last_error == "withdrawal_cancellation_unsafe"
    assert real["snapshot"](payment).reserved_amount == 125
    assert balance(real) == 1000


def test_unsubmitted_frozen_withdrawal_can_resume_after_operator_unfreeze(real):
    payment = real["queue"]()
    with Session(real["api"][1]) as db:
        db.get(User, real["users"][0]).is_frozen = True
        db.commit()
    real["step"](payment)
    assert real["snapshot"](payment).last_error == "account_not_eligible"
    assert real["gateway"].posts == []
    with Session(real["api"][1]) as db:
        db.get(User, real["users"][0]).is_frozen = False
        db.commit()
    success(real, payment)
    assert real["snapshot"](payment).status == "succeeded"
    assert len(real["gateway"].posts) == 1
    check(real)


def test_worker_never_submits_a_payout_if_its_reservation_is_missing(real):
    payment = real["queue"]()
    with Session(real["api"][1]) as db:
        db.get(PaymentIntent, uuid.UUID(payment["payment_id"])).reserved_amount = 0
        account = db.execute(select(Account).where(Account.user_id == real["users"][0], Account.account_type == AccountType.user_wallet)).scalar_one()
        account.reserved_balance = 0
        db.commit()
    real["step"](payment)
    assert real["snapshot"](payment).status == "review"
    assert real["gateway"].posts == []
    check(real)


def test_crash_after_claim_is_recovered_when_lease_expires(real):
    payment = real["queue"]()
    worker = PaymentWorker(real["sessions"], real["gateway"])
    snapshot = asyncio.run(worker.claim(uuid.UUID(payment["payment_id"])))
    assert real["step"](payment) is False
    with Session(real["api"][1]) as db:
        db.get(PaymentIntent, snapshot.id).lease_until = utcnow() - timedelta(seconds=1)
        db.commit()
    real["step"](payment)
    assert len(real["gateway"].posts) == 1
    check(real)


def test_crash_during_ledger_commit_recovers_without_resending_payout(real, monkeypatch):
    class ProcessCrash(BaseException): pass
    payment = real["queue"]()
    real["step"](payment)
    reference = real["snapshot"](payment).provider_reference
    real["gateway"].remote[reference]["status"] = "success"
    original = LedgerService.finalize

    async def crash(*args): raise ProcessCrash()

    monkeypatch.setattr(LedgerService, "finalize", crash)
    with pytest.raises(ProcessCrash): real["step"](payment)
    assert balance(real) == 1000
    assert real["snapshot"](payment).reserved_amount == 125
    with Session(real["api"][1]) as db:
        db.get(PaymentIntent, uuid.UUID(payment["payment_id"])).lease_until = utcnow() - timedelta(seconds=1)
        db.commit()
    monkeypatch.setattr(LedgerService, "finalize", original)
    real["step"](payment)
    assert real["snapshot"](payment).status == "succeeded"
    assert real["gateway"].posts == [("withdraw", reference)]
    check(real)


def test_concurrent_workers_claim_one_payment(real):
    payment = real["queue"]()
    async def run():
        return await asyncio.gather(*(PaymentWorker(real["sessions"], real["gateway"]).process_one(uuid.UUID(payment["payment_id"])) for _ in range(4)))
    results = asyncio.run(run())
    assert results.count(True) == 1
    assert len(real["gateway"].posts) == 1
    check(real)


def test_stale_worker_cannot_post_after_lease_takeover(real):
    payment = real["queue"]()
    worker = PaymentWorker(real["sessions"], real["gateway"])
    stale = asyncio.run(worker.claim(uuid.UUID(payment["payment_id"])))
    with Session(real["api"][1]) as db:
        db.get(PaymentIntent, stale.id).lease_until = utcnow() - timedelta(seconds=1)
        db.commit()
    real["step"](payment)
    asyncio.run(worker.apply(stale, real["gateway"].data(stale, "success")))
    assert real["snapshot"](payment).status == "pending"
    assert balance(real) == 1000
    check(real)


@pytest.mark.parametrize("status", ["failed", "reversed"])
def test_verified_failure_releases_hold_without_posting_customer_money(real, status):
    payment = real["queue"]()
    real["step"](payment)
    real["gateway"].remote[real["snapshot"](payment).provider_reference]["status"] = status
    real["step"](payment)
    assert real["snapshot"](payment).reserved_amount == 0
    assert balance(real) == 1000
    check(real)


@pytest.mark.parametrize("field,value", [("amount", 999), ("currency", "USD"), ("domain", "live"), ("recipient", {"recipient_code": "RCP_someone_else"})])
def test_mismatched_provider_data_never_releases_or_spends_hold(real, field, value):
    payment = real["queue"]()
    real["step"](payment)
    data = real["gateway"].remote[real["snapshot"](payment).provider_reference]
    data.update(status="success")
    data[field] = value
    real["step"](payment)
    assert real["snapshot"](payment).status == "review"
    assert real["snapshot"](payment).reserved_amount == 125
    assert balance(real) == 1000
    check(real)


def test_late_reversal_uses_compensating_entries_once(real):
    payment = real["queue"]()
    reference = success(real, payment)
    real["gateway"].remote[reference]["status"] = "reversed"
    real["step"](payment)
    real["step"](payment)
    assert real["snapshot"](payment).status == "reversed"
    assert balance(real) == 1000
    with Session(real["api"][1]) as db:
        assert len(db.execute(select(Transaction).where(Transaction.type == TransactionType.reversal)).scalars().all()) == 1
    check(real)


def test_reversal_after_spent_coverage_books_platform_cost_without_negative_user_balance(real):
    payment = real["queue"]()
    reference = success(real, payment)
    async def spend_coverage():
        async with real["sessions"]() as db:
            insurance = await get_or_create_account(db, AccountType.user_insurance, real["users"][0])
            wallet_account = await get_or_create_account(db, AccountType.user_wallet, real["users"][0])
            ledger = LedgerService(db)
            txn = await ledger.start_transaction(type=TransactionType.insurance_claim_payout, amount=Decimal(".25"))
            await ledger.post_entries(txn, [(insurance, "D", Decimal(".25")), (wallet_account, "C", Decimal(".25"))])
            await db.commit()
    asyncio.run(spend_coverage())
    real["gateway"].remote[reference]["status"] = "reversed"
    real["step"](payment)
    assert real["snapshot"](payment).status == "reversed"
    assert balance(real) == Decimal("1000.25")
    with Session(real["api"][1]) as db:
        assert db.execute(select(ReconciliationIssue).where(ReconciliationIssue.code == "withdrawal_incentive_reversal_cost")).scalar_one()
    check(real)


def test_later_provider_fee_adjustment_is_booked_once(real):
    payment = real["queue"]("deposit")
    reference = success(real, payment)
    real["gateway"].remote[reference]["fees"] = 125
    real["step"](payment)
    real["step"](payment)
    with Session(real["api"][1]) as db:
        expense = db.execute(select(Account).where(Account.account_type == AccountType.platform_payment_expense)).scalar_one()
        assert expense.balance == Decimal("-1.25")
    assert balance(real) == 1100
    check(real)


def test_deposit_reversal_shortfall_is_booked_and_frozen_not_overdrawn(real):
    payment = real["queue"]("deposit")
    reference = success(real, payment)
    assert real["send"]("transfer", transfer_payload(1050)).status_code == 201
    real["gateway"].remote[reference]["status"] = "reversed"
    real["step"](payment)
    assert real["snapshot"](payment).status == "reversed"
    assert balance(real) == 0
    with Session(real["api"][1]) as db:
        assert db.get(User, real["users"][0]).is_frozen
        assert db.execute(select(ReconciliationIssue).where(ReconciliationIssue.code == "deposit_reversal_shortfall")).scalar_one()
    check(real)


def webhook(real, payment, *, status="transfer.success", signature=True):
    body = json.dumps({"event": status, "data": {"reference": real["snapshot"](payment).provider_reference,
                                               "status": "success", "amount": 1}}).encode()
    digest = hmac.new(settings.PAYSTACK_SECRET_KEY.get_secret_value().encode(), body, hashlib.sha512).hexdigest()
    return real["api"][0].post("/api/payments/webhooks/paystack", content=body,
                                headers={"x-paystack-signature": digest if signature else "invalid", "content-type": "application/json"})


def test_webhook_is_authenticated_deduplicated_and_only_queues_verification(real):
    payment = real["queue"]()
    assert webhook(real, payment, signature=False).status_code == 401
    assert webhook(real, payment).status_code == 200
    assert webhook(real, payment).status_code == 200
    assert balance(real) == 1000
    with Session(real["api"][1]) as db:
        assert len(db.execute(select(PaymentEvent)).scalars().all()) == 1
    real["step"](payment)
    assert real["snapshot"](payment).status == "pending"  # event success wasn't trusted
    check(real)


def test_old_failure_webhook_cannot_undo_verified_success(real):
    payment = real["queue"]()
    success(real, payment)
    assert webhook(real, payment, status="transfer.failed").status_code == 200
    real["step"](payment)
    assert real["snapshot"](payment).status == "succeeded"
    assert balance(real) == 875
    check(real)


def timestamped_headers(body, *, timestamp=None, key=b"whsec_integration_test"):
    timestamp = int(time.time()) if timestamp is None else timestamp
    signature = hmac.new(key, str(timestamp).encode() + b"." + body, hashlib.sha512).hexdigest()
    return {"content-type": "application/json", "paystack-signature": f"t={timestamp},v1=whk_test:{signature}"}


@pytest.mark.parametrize("case", ["missing", "tampered", "wrong_secret", "stale", "future", "duplicate_timestamp", "legacy_downgrade"])
def test_timestamped_webhook_rejects_invalid_signature_without_persistence(real, monkeypatch, case):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_integration_test"))
    body = b'{"event":"ping","data":{}}'
    headers = timestamped_headers(body)
    if case == "missing":headers.pop("paystack-signature")
    if case == "tampered":body += b" "
    if case == "wrong_secret":headers = timestamped_headers(body, key=b"whsec_wrong")
    if case == "stale":headers = timestamped_headers(body, timestamp=int(time.time()) - 601)
    if case == "future":headers = timestamped_headers(body, timestamp=int(time.time()) + 601)
    if case == "duplicate_timestamp":headers["paystack-signature"] += ",t=" + str(int(time.time()))
    if case == "legacy_downgrade":
        headers = {"x-paystack-signature": hmac.new(settings.PAYSTACK_SECRET_KEY.get_secret_value().encode(),body,hashlib.sha512).hexdigest()}
    assert real["api"][0].post("/api/payments/webhooks/paystack",content=body,headers=headers).status_code == 401
    with Session(real["api"][1]) as db:
        assert not db.execute(select(PaymentEvent)).first()
    check(real)


def test_timestamped_duplicate_resends_with_new_signature_queue_one_event(real, monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_integration_test"))
    payment = real["queue"]()
    real["step"](payment)
    reference = real["snapshot"](payment).provider_reference
    body = json.dumps({"event":"transfer.success","data":{"reference":reference,"amount":1,"status":"failed"}}).encode()
    for offset in range(3):
        assert real["api"][0].post("/api/payments/webhooks/paystack",content=body,
            headers=timestamped_headers(body,timestamp=int(time.time()) + offset)).status_code == 200
    with Session(real["api"][1]) as db:
        assert len(db.execute(select(PaymentEvent)).scalars().all()) == 1
    assert balance(real) == 1000
    real["gateway"].remote[reference]["status"] = "success"
    for _ in range(2):real["step"](payment)
    assert balance(real) == 875
    assert len(real["gateway"].posts) == 1
    check(real)


@pytest.mark.parametrize("sequence", [("transfer.success","transfer.failed"), ("transfer.failed","transfer.success"), ("transfer.reversed","transfer.success")])
def test_timestamped_out_of_order_events_cannot_override_verified_provider_state(real, monkeypatch, sequence):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_integration_test"))
    payment = real["queue"]()
    reference = success(real, payment)
    for event in sequence:
        body = json.dumps({"event":event,"data":{"reference":reference,"amount":1}}).encode()
        assert real["api"][0].post("/api/payments/webhooks/paystack",content=body,headers=timestamped_headers(body)).status_code == 200
        real["step"](payment)
        assert real["snapshot"](payment).status == "succeeded" and balance(real) == 875
    assert len(real["gateway"].posts) == 1
    check(real)


def test_timestamped_stale_success_event_cannot_revive_cancelled_withdrawal(real, monkeypatch):
    monkeypatch.setattr(settings, "PAYSTACK_WEBHOOK_SECRET", SecretStr("whsec_integration_test"))
    payment = blocked(real)
    cancel_request(real,payment);real["step"](payment)
    body = json.dumps({"event":"transfer.success","data":{"reference":real["snapshot"](payment).provider_reference}}).encode()
    assert real["api"][0].post("/api/payments/webhooks/paystack",content=body,headers=timestamped_headers(body)).status_code == 200
    real["step"](payment)
    assert real["snapshot"](payment).status == "cancelled" and balance(real) == 1000
    assert len(real["gateway"].posts) == 1
    check(real)


def test_real_request_replay_returns_same_durable_intent(real):
    key = str(uuid.uuid4())
    first = real["queue"](key=key)
    second = real["queue"](key=key)
    assert first == second
    assert real["snapshot"](first).reserved_amount == 125
    check(real)


def test_legacy_withdrawal_fingerprint_survives_new_optional_beneficiary_field(wallet):
    from app.models.idempotency import IdempotencyRecord
    key = str(uuid.uuid4())
    body = {"amount": "50.00", "bank_account_number": "0123456789", "bank_code": "058", "narration": None}
    old_hash = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    legacy_response = {"reference": "PRE-PAYSTACK-RESULT", "status": "completed"}
    with Session(wallet["api"][1]) as db:
        db.add(IdempotencyRecord(user_id=wallet["users"][0], key=key, operation="withdraw",
                                request_hash=old_hash, status_code=201, response_body=legacy_response))
        db.commit()
    result = wallet["send"]("withdraw", {**body, "amount": 50, "pin": "5294"}, key=key)
    assert result.status_code == 201
    assert result.json() == legacy_response
    assert wallet["calls"]["withdraw"] == 0


def test_payment_read_is_owner_scoped(real):
    payment = real["queue"]()
    assert real["api"][0].get(f"/api/payments/{payment['payment_id']}", headers=real["headers"][1]).status_code == 404
    assert real["api"][0].get(f"/api/payments/{payment['payment_id']}", headers=real["headers"][0]).status_code == 200


def test_real_withdrawal_requires_an_owned_confirmed_beneficiary(real):
    other = real["send"]("withdraw", {"amount": 10, "pin": "5294", "beneficiary_id": real["beneficiary"]}, user=1)
    assert other.status_code == 400
    raw = real["send"]("withdraw", {"amount": 10, "pin": "5294", "bank_account_number": "0123456789", "bank_code": "058"})
    assert raw.status_code == 400
    assert real["gateway"].posts == []
    check(real)


def test_beneficiary_confirmation_uses_provider_name_and_is_deduplicated(real, monkeypatch):
    from app.api import payments
    monkeypatch.setattr(payments, "paystack", real["gateway"])
    payload = {"account_number": "0123456789", "bank_code": "058"}
    a = real["api"][0].post("/api/payments/beneficiaries", headers=real["headers"][0], json=payload)
    b = real["api"][0].post("/api/payments/beneficiaries", headers=real["headers"][0], json=payload)
    assert a.status_code == b.status_code == 201, a.text
    assert a.json() == b.json()
    assert a.json()["account_name"] == "Confirmed Customer"
    assert "account_number" not in a.json()


def test_settlement_reconciles_missing_callback_and_books_bank_receipt_once(real):
    payment = real["queue"]("deposit")
    real["step"](payment)
    reference = real["snapshot"](payment).provider_reference
    remote = real["gateway"].remote[reference]
    remote["status"] = "success"
    real["gateway"].headers = [{"id": 123, "domain": "test", "currency": "NGN", "status": "success",
                               "total_processed": 10000, "total_fees": 100, "effective_amount": 9900, "deductions": None}]
    real["gateway"].items[123] = [remote]
    reconciler = SettlementReconciler(real["sessions"], real["gateway"])
    asyncio.run(reconciler.run())
    asyncio.run(reconciler.run())
    assert balance(real) == 1100
    with Session(real["api"][1]) as db:
        report = db.execute(select(SettlementReport)).scalar_one()
        assert report.status == "matched"
        assert report.bank_transaction_id is None
        report_id = str(report.id)
    body = {"amount_minor": 9900, "bank_reference": "statement-reference-123"}
    a = real["api"][0].post(f"/api/admin/settlements/{report_id}/bank-receipt", json=body, headers=real["headers"][2])
    b = real["api"][0].post(f"/api/admin/settlements/{report_id}/bank-receipt", json=body, headers=real["headers"][2])
    assert a.status_code == b.status_code == 200, a.text
    assert a.json() == b.json()
    check(real)


def test_unknown_settlement_transaction_is_flagged_without_issuing_wallet_value(real):
    gateway = real["gateway"]
    gateway.headers = [{"id": 124, "domain": "test", "currency": "NGN", "status": "success",
                        "total_processed": 10000, "total_fees": 100, "effective_amount": 9900}]
    gateway.items[124] = [{"reference": "unknown-payment-reference", "domain": "test", "currency": "NGN",
                          "status": "success", "amount": 10000, "fees": 100}]
    asyncio.run(SettlementReconciler(real["sessions"], gateway).run())
    assert balance(real) == 1000
    with Session(real["api"][1]) as db:
        assert db.execute(select(SettlementReport)).scalar_one().status == "needs_review"
    check(real)


def test_settlement_deductions_require_review_and_cannot_confirm_bank_receipt(real):
    gateway = real["gateway"]
    gateway.headers = [{"id": 125, "domain": "test", "currency": "NGN", "status": "success",
                        "total_processed": 0, "total_fees": 0, "effective_amount": 0, "deductions": {"adjustment": 100}}]
    gateway.items[125] = []
    asyncio.run(SettlementReconciler(real["sessions"], gateway).run())
    with Session(real["api"][1]) as db:
        report = db.execute(select(SettlementReport)).scalar_one()
        assert report.status == "needs_review"
        report_id = str(report.id)
    result = real["api"][0].post(f"/api/admin/settlements/{report_id}/bank-receipt", headers=real["headers"][2],
                                 json={"amount_minor": 100, "bank_reference": "unverified-statement"})
    assert result.status_code == 409


def test_incomplete_reconciliation_is_durable_and_does_not_advance_success_cursor(real):
    async def unavailable(*args): raise ProviderError("incomplete_pagination")
    real["gateway"].settlements = unavailable
    with pytest.raises(ProviderError):
        asyncio.run(SettlementReconciler(real["sessions"], real["gateway"]).run())
    with Session(real["api"][1]) as db:
        run = db.execute(select(ReconciliationRun)).scalar_one()
        assert run.status == "failed"
        assert run.last_error == "settlement_fetch_or_processing_failed"


def test_reconciliation_records_local_ledger_drift_and_fails_the_run(real):
    with Session(real["api"][1]) as db:
        account = db.execute(select(Account).where(Account.user_id == real["users"][0], Account.account_type == AccountType.user_wallet)).scalar_one()
        account.balance += 1
        db.commit()
    with pytest.raises(ProviderError):
        asyncio.run(SettlementReconciler(real["sessions"], real["gateway"]).run())
    with Session(real["api"][1]) as db:
        assert db.execute(select(ReconciliationRun)).scalar_one().status == "failed"
        assert db.execute(select(ReconciliationIssue).where(ReconciliationIssue.code == "account_ledger_drift")).scalar_one()


def test_non_admin_cannot_retry_payments_or_confirm_receipts(real):
    payment = real["queue"]()
    assert real["api"][0].post(f"/api/admin/payments/{payment['payment_id']}/retry", headers=real["headers"][0]).status_code == 403
    assert real["api"][0].get("/api/admin/settlements", headers=real["headers"][0]).status_code == 403


def test_operator_reconciliation_job_survives_queued_request_and_worker_claim(real):
    body = {"start_at": (utcnow() - timedelta(days=1)).isoformat(), "end_at": utcnow().isoformat()}
    response = real["api"][0].post("/api/admin/reconciliation/runs", headers=real["headers"][2], json=body)
    assert response.status_code == 202, response.text
    run_id = uuid.UUID(response.json()["id"])
    asyncio.run(SettlementReconciler(real["sessions"], real["gateway"]).run(run_id=run_id))
    with Session(real["api"][1]) as db:
        assert db.get(ReconciliationRun, run_id).status == "completed"


def test_live_guard_refuses_a_database_funded_by_mock_money(real, monkeypatch):
    from app.services.live_payments import validate_live_database
    monkeypatch.setattr(settings, "PAYSTACK_MODE", "live")
    async def validate():
        async with real["sessions"]() as db:
            await validate_live_database(db)
    with pytest.raises(ValueError, match="separate database"):
        asyncio.run(validate())


def test_live_guard_checks_zero_balances_and_rejects_unbacked_wallet_credit(wallet, database, monkeypatch):
    from app.services.live_payments import validate_live_database
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "paystack")
    monkeypatch.setattr(settings, "PAYSTACK_MODE", "live")
    async def validate():
        async with async_sessionmaker(database[1])() as db:
            await validate_live_database(db)
    asyncio.run(validate())
    with Session(wallet["api"][1]) as db:
        account = db.execute(select(Account).where(Account.user_id == wallet["users"][0], Account.account_type == AccountType.user_wallet)).scalar_one()
        account.balance = 1
        db.commit()
    with pytest.raises(ValueError, match="discrepancies"):
        asyncio.run(validate())
