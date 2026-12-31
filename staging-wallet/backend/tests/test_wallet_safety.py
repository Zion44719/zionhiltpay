import asyncio
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from threading import Lock
import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.orm import Session

from app.core.security import create_access_token, hash_pin
from app.models.account import Account, AccountType
from app.models.config import PlatformConfig
from app.models.idempotency import IdempotencyRecord
from app.models.transaction import Transaction, TransactionType, TransactionStatus, LedgerEntry
from app.models.user import User
from app.models.user import UserRole
from app.models.device import Device, InsuranceClaim, DeviceType, DeviceStatus
from app.services.ledger import LedgerService, get_or_create_account, InsufficientFundsError, LedgerImbalanceError
from app.services.payment_gateway import payment_gateway, GatewayResult
from app.api import wallet as wallet_api


@pytest.fixture
def wallet(api, monkeypatch):
    calls = {"deposit": 0, "withdraw": 0}
    guard = Lock()

    async def gateway(operation):
        with guard:
            calls[operation] += 1
        await asyncio.sleep(.02)
        return GatewayResult(True, f"TEST-{uuid.uuid4()}", "Approved")

    async def deposit(*args, **kwargs):
        return await gateway("deposit")

    async def withdraw(*args, **kwargs):
        return await gateway("withdraw")

    monkeypatch.setattr(payment_gateway, "initiate_deposit", deposit)
    monkeypatch.setattr(payment_gateway, "initiate_withdrawal", withdraw)
    pin = hash_pin("5294")
    users = []
    with Session(api[1]) as db:
        db.add(PlatformConfig(id=1, fraud_velocity_max_txns=1000))
        for index in range(3):
            user = User(full_name=f"Customer {index}", email=f"user{index}@example.com",
                        phone_number=f"+234801234567{index}", password_hash="unused-test-password",
                        pin_hash=pin, pin_set=True, email_verified=True)
            db.add(user)
            db.flush()
            users.append(user.id)
            for kind in (AccountType.user_wallet, AccountType.user_reward, AccountType.user_insurance):
                db.add(Account(user_id=user.id, account_type=kind))
        db.commit()
    headers = [{"Authorization": f"Bearer {create_access_token(str(user), 'user')}"} for user in users]

    def send(operation, payload, user=0, key=None):
        return api[0].post(f"/api/wallet/{operation}", json=payload,
                           headers={**headers[user], "Idempotency-Key": key or str(uuid.uuid4())})

    def fund(amount=1000, user=0):
        response = send("deposit", {"amount": amount}, user)
        assert response.status_code == 201, response.text

    return {"api": api, "users": users, "headers": headers, "send": send, "fund": fund, "calls": calls}


def transfer_payload(amount=100, recipient=1):
    return {"amount": amount, "pin": "5294", "recipient_identifier": f"user{recipient}@example.com"}


def withdrawal_payload(amount=50):
    return {"amount": amount, "pin": "5294", "bank_account_number": "0123456789", "bank_code": "058"}


def balance(wallet, user=0, kind=AccountType.user_wallet):
    with Session(wallet["api"][1]) as db:
        return db.execute(select(Account.balance).where(
            Account.user_id == wallet["users"][user], Account.account_type == kind
        )).scalar_one()


def reconcile(wallet):
    with Session(wallet["api"][1]) as db:
        entries = db.execute(select(LedgerEntry)).scalars().all()
        accounts = db.execute(select(Account)).scalars().all()
        transactions = db.execute(select(Transaction)).scalars().all()
        for account in accounts:
            total = sum((entry.amount if entry.direction == "C" else -entry.amount)
                        for entry in entries if entry.account_id == account.id)
            assert account.balance == total, (account.id, account.balance, total)
            assert account.account_type in (AccountType.external_gateway, AccountType.platform_payment_expense, AccountType.bank_settlement) or account.balance >= 0
        for transaction in transactions:
            legs = [entry for entry in entries if entry.transaction_id == transaction.id]
            if transaction.status in (TransactionStatus.completed, TransactionStatus.reversed):
                assert len(legs) >= 2
                assert sum(entry.amount if entry.direction == "C" else -entry.amount for entry in legs) == 0
            else:
                assert not legs


def test_concurrent_deposits_do_not_lose_customer_or_platform_credits(wallet):
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda i: wallet["send"]("deposit", {"amount": 100}, user=i % 2), range(8)))
    assert all(response.status_code == 201 for response in responses), [r.text for r in responses]
    assert balance(wallet, 0) == balance(wallet, 1) == Decimal("400")
    assert wallet["calls"]["deposit"] == 8
    with Session(wallet["api"][1]) as db:
        assert len(db.execute(select(Account).where(Account.user_id.is_(None))).scalars().all()) == 1
    reconcile(wallet)


def test_opposite_direction_transfers_do_not_deadlock(wallet):
    wallet["fund"](1000, 0)
    wallet["fund"](1000, 1)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda i: wallet["send"]("transfer", transfer_payload(recipient=1-i), user=i), range(2)))
    assert [r.status_code for r in responses] == [201, 201], [r.text for r in responses]
    assert balance(wallet, 0) == balance(wallet, 1) == Decimal("998.50")
    reconcile(wallet)


def test_multiple_senders_do_not_overwrite_recipient_credits(wallet):
    wallet["fund"](1000, 0)
    wallet["fund"](1000, 1)
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda i: wallet["send"]("transfer", transfer_payload(recipient=2), user=i % 2), range(6)))
    assert all(r.status_code == 201 for r in responses), [r.text for r in responses]
    assert balance(wallet, 2) == Decimal("600")
    assert balance(wallet, 0) == balance(wallet, 1) == Decimal("695.50")
    reconcile(wallet)


def test_balance_snapshot_does_not_mix_values_across_a_payment_commit(wallet, monkeypatch):
    wallet["fund"](1000)
    original = wallet_api.get_or_create_account
    triggered = False

    async def interleaved(db, kind, user_id=None, currency="NGN"):
        nonlocal triggered
        account = await original(db, kind, user_id, currency)
        if not triggered and kind == AccountType.user_wallet and user_id == wallet["users"][0]:
            triggered = True
            response = await asyncio.to_thread(wallet["send"], "transfer", transfer_payload())
            assert response.status_code == 201, response.text
        return account

    monkeypatch.setattr(wallet_api, "get_or_create_account", interleaved)
    response = wallet["api"][0].get("/api/wallet/balance", headers=wallet["headers"][0])
    assert response.status_code == 200, response.text
    assert response.json() == {"wallet_balance": 898.5, "reward_balance": .5, "insurance_balance": .02, "currency": "NGN", "reserved_balance": 0, "ledger_balance": 898.5}
    reconcile(wallet)


def test_competing_withdrawals_cannot_spend_the_same_funds(wallet):
    wallet["fund"](100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: wallet["send"]("withdraw", withdrawal_payload()), range(2)))
    assert sorted(r.status_code for r in responses) == [201, 400]
    assert wallet["calls"]["withdraw"] == 1
    assert balance(wallet) == Decimal("25")
    reconcile(wallet)


def test_transfer_and_withdrawal_share_available_funds(wallet):
    wallet["fund"](100)
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = [pool.submit(wallet["send"], "transfer", transfer_payload(60)),
                 pool.submit(wallet["send"], "withdraw", withdrawal_payload())]
        responses = [task.result() for task in tasks]
    assert sorted(r.status_code for r in responses) == [201, 400]
    assert balance(wallet) in (Decimal("39.10"), Decimal("25"))
    reconcile(wallet)


@pytest.mark.parametrize("mode", ["debit", "credit"])
def test_ledger_refreshes_stale_accounts_under_concurrency(wallet, database, mode):
    if mode == "debit":
        wallet["fund"](100)

    async def exercise():
        sessions = async_sessionmaker(database[1], expire_on_commit=False, autoflush=False)
        barrier = asyncio.Barrier(2)

        async def move():
            async with sessions() as db:
                ledger = LedgerService(db)
                account = await get_or_create_account(db, AccountType.user_wallet, wallet["users"][0])
                external = await get_or_create_account(db, AccountType.external_gateway)
                txn = await ledger.start_transaction(type=TransactionType.transfer, amount=Decimal("80"))
                await barrier.wait()
                entries = ([(account, "D", 80), (external, "C", 80)] if mode == "debit" else
                           [(external, "D", 80), (account, "C", 80)])
                try:
                    await ledger.post_entries(txn, entries)
                    outcome = "completed"
                except InsufficientFundsError:
                    await ledger.fail(txn, "Insufficient funds")
                    outcome = "rejected"
                await db.commit()
                return outcome

        return await asyncio.gather(move(), move())

    # Provision external account before the barrier, avoiding a cold-start
    # provisioning lock intentionally held until commit by get_or_create.
    if mode == "credit":
        async def provision():
            async with async_sessionmaker(database[1])() as db:
                await get_or_create_account(db, AccountType.external_gateway)
                await db.commit()
        asyncio.run(provision())
    outcomes = asyncio.run(exercise())
    assert sorted(outcomes) == (["completed", "rejected"] if mode == "debit" else ["completed", "completed"])
    assert balance(wallet) == (Decimal("20") if mode == "debit" else Decimal("160"))
    reconcile(wallet)


@pytest.mark.parametrize("failure", ["insufficient", "imbalance"])
def test_posting_failure_rolls_back_all_legs_even_if_failure_is_committed(wallet, database, failure):
    async def exercise():
        async with async_sessionmaker(database[1], expire_on_commit=False)() as db:
            ledger = LedgerService(db)
            a = await get_or_create_account(db, AccountType.user_wallet, wallet["users"][0])
            b = await get_or_create_account(db, AccountType.user_wallet, wallet["users"][1])
            external = await get_or_create_account(db, AccountType.external_gateway)
            txn = await ledger.start_transaction(type=TransactionType.transfer, amount=Decimal("10"))
            entries = [(b, "C", 10), (a, "D", 10)] if failure == "insufficient" else [(external, "D", 10), (a, "C", 9)]
            with pytest.raises(InsufficientFundsError if failure == "insufficient" else LedgerImbalanceError):
                await ledger.post_entries(txn, entries)
            await ledger.fail(txn, "Rejected")
            await db.commit()
    asyncio.run(exercise())
    assert balance(wallet) == balance(wallet, 1) == 0
    reconcile(wallet)


@pytest.mark.parametrize("operation", ["deposit", "transfer", "withdraw"])
def test_successful_requests_replay_exact_response_once(wallet, operation):
    if operation != "deposit":
        wallet["fund"](1000)
    payload = {"deposit": {"amount": 100}, "transfer": transfer_payload(), "withdraw": withdrawal_payload()}[operation]
    key = str(uuid.uuid4())
    first = wallet["send"](operation, payload, key=key)
    second = wallet["send"](operation, payload, key=key)
    assert first.status_code == second.status_code == 201, first.text
    assert first.json() == second.json()
    assert second.headers["idempotency-replayed"] == "true"
    with Session(wallet["api"][1]) as db:
        assert len(db.execute(select(Transaction).where(Transaction.id == uuid.UUID(first.json()["id"]))).scalars().all()) == 1
    reconcile(wallet)


@pytest.mark.parametrize("operation", ["deposit", "transfer", "withdraw"])
def test_simultaneous_duplicate_requests_have_one_effect(wallet, operation):
    if operation != "deposit":
        wallet["fund"](1000)
    payload = {"deposit": {"amount": 100}, "transfer": transfer_payload(), "withdraw": withdrawal_payload()}[operation]
    key = str(uuid.uuid4())
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda _: wallet["send"](operation, payload, key=key), range(6)))
    assert all(r.status_code == 201 for r in responses), [r.text for r in responses]
    assert len({r.json()["id"] for r in responses}) == 1
    assert wallet["calls"]["withdraw"] == (1 if operation == "withdraw" else 0)
    assert wallet["calls"]["deposit"] == 1
    reconcile(wallet)


@pytest.mark.parametrize("change", ["amount", "recipient", "narration", "operation"])
def test_key_reuse_with_changed_details_is_rejected(wallet, change):
    wallet["fund"](1000)
    key = str(uuid.uuid4())
    payload = transfer_payload()
    assert wallet["send"]("transfer", payload, key=key).status_code == 201
    modified = dict(payload)
    if change == "amount": modified["amount"] = 101
    if change == "recipient": modified["recipient_identifier"] = "user2@example.com"
    if change == "narration": modified["narration"] = "Different intent"
    response = wallet["send"]("deposit" if change == "operation" else "transfer",
                               {"amount": 100} if change == "operation" else modified, key=key)
    assert response.status_code == 409
    assert balance(wallet, 1) == 100
    assert balance(wallet, 2) == 0
    reconcile(wallet)


def test_withdrawal_key_binds_full_bank_details(wallet):
    wallet["fund"](1000)
    key = str(uuid.uuid4())
    assert wallet["send"]("withdraw", withdrawal_payload(), key=key).status_code == 201
    response = wallet["send"]("withdraw", {**withdrawal_payload(), "bank_account_number": "1111456789"}, key=key)
    assert response.status_code == 409
    assert wallet["calls"]["withdraw"] == 1
    reconcile(wallet)


def test_equivalent_decimal_amounts_replay_original_quote(wallet):
    wallet["fund"](1000)
    key = str(uuid.uuid4())
    a = wallet["send"]("transfer", transfer_payload(100), key=key)
    with Session(wallet["api"][1]) as db:
        db.get(PlatformConfig, 1).transaction_fee_rate = Decimal(".02")
        db.commit()
    b = wallet["send"]("transfer", transfer_payload("100.00"), key=key)
    assert a.status_code == b.status_code == 201
    assert a.json() == b.json()
    assert a.json()["fee_amount"] == 1.50
    reconcile(wallet)


def test_idempotency_key_is_scoped_to_the_authenticated_user(wallet):
    key = str(uuid.uuid4())
    a = wallet["send"]("deposit", {"amount": 100}, user=0, key=key)
    b = wallet["send"]("deposit", {"amount": 100}, user=1, key=key)
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] != b.json()["id"]
    assert balance(wallet, 0) == balance(wallet, 1) == 100
    reconcile(wallet)


def test_replay_does_not_require_an_obsolete_pin(wallet):
    wallet["fund"](1000)
    key = str(uuid.uuid4())
    first = wallet["send"]("transfer", transfer_payload(), key=key)
    # A replay is authorized by the authenticated owner and never moves funds.
    second = wallet["send"]("transfer", {**transfer_payload(), "pin": "9999"}, key=key)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    reconcile(wallet)


def test_invalid_pin_does_not_reserve_the_key(wallet):
    wallet["fund"](1000)
    key = str(uuid.uuid4())
    assert wallet["send"]("transfer", {**transfer_payload(), "pin": "9999"}, key=key).status_code == 400
    assert wallet["send"]("transfer", transfer_payload(), key=key).status_code == 201
    reconcile(wallet)


def test_insufficient_funds_result_remains_stable_after_funding(wallet):
    key = str(uuid.uuid4())
    a = wallet["send"]("transfer", transfer_payload(), key=key)
    assert a.status_code == 400
    wallet["fund"](1000)
    b = wallet["send"]("transfer", transfer_payload(), key=key)
    assert b.status_code == 400
    assert b.json() == a.json()
    assert b.headers["idempotency-replayed"] == "true"
    assert balance(wallet, 1) == 0
    assert wallet["send"]("transfer", transfer_payload()).status_code == 201
    reconcile(wallet)


@pytest.mark.parametrize("operation", ["deposit", "withdraw"])
def test_gateway_decline_is_persisted_and_not_repeated(wallet, monkeypatch, operation):
    if operation == "withdraw": wallet["fund"](1000)
    calls = []

    async def decline(*args, **kwargs):
        calls.append(1)
        return GatewayResult(False, "DECLINED", "Declined by provider")

    monkeypatch.setattr(payment_gateway, "initiate_deposit" if operation == "deposit" else "initiate_withdrawal", decline)
    key = str(uuid.uuid4())
    payload = {"amount": 100} if operation == "deposit" else withdrawal_payload()
    a = wallet["send"](operation, payload, key=key)
    b = wallet["send"](operation, payload, key=key)
    assert a.status_code == b.status_code == 402
    assert a.json() == b.json()
    assert len(calls) == 1
    reconcile(wallet)


def test_fraud_block_is_cached_without_duplicate_flags(wallet):
    wallet["fund"](200000)
    key = str(uuid.uuid4())
    a = wallet["send"]("transfer", transfer_payload(150000), key=key)
    b = wallet["send"]("transfer", transfer_payload(150000), key=key)
    assert a.status_code == b.status_code == 403
    assert a.json() == b.json()
    with Session(wallet["api"][1]) as db:
        transactions = db.execute(select(Transaction).where(Transaction.type == TransactionType.transfer)).scalars().all()
        assert len(transactions) == 1
        assert transactions[0].status == TransactionStatus.flagged
    assert balance(wallet) == 200000
    reconcile(wallet)


def test_unexpected_failure_rolls_back_key_transaction_and_entries(wallet, monkeypatch):
    key = str(uuid.uuid4())
    original = LedgerService.finalize

    async def broken(*args):
        raise RuntimeError("Simulated failure before commit")

    monkeypatch.setattr(LedgerService, "finalize", broken)
    assert wallet["send"]("deposit", {"amount": 100}, key=key).status_code == 500
    assert balance(wallet) == 0
    with Session(wallet["api"][1]) as db:
        assert not db.execute(select(IdempotencyRecord)).scalars().all()
        assert not db.execute(select(Transaction)).scalars().all()
        assert not db.execute(select(LedgerEntry)).scalars().all()
    monkeypatch.setattr(LedgerService, "finalize", original)
    assert wallet["send"]("deposit", {"amount": 100}, key=key).status_code == 201
    reconcile(wallet)


@pytest.mark.parametrize("key", [None, "short", "contains spaces in key", "x" * 129])
def test_required_idempotency_key_is_validated(wallet, key):
    headers = dict(wallet["headers"][0])
    if key is not None: headers["Idempotency-Key"] = key
    response = wallet["api"][0].post("/api/wallet/deposit", json={"amount": 100}, headers=headers)
    assert response.status_code == 422
    assert wallet["calls"]["deposit"] == 0


@pytest.mark.parametrize("amount", ["0.001", "NaN", "Infinity", 0, -1, "10000000000000000"])
def test_invalid_money_is_rejected_before_posting(wallet, amount):
    assert wallet["send"]("transfer", {**transfer_payload(), "amount": amount}).status_code == 422
    reconcile(wallet)


def test_existing_schema_migration_is_repeatable(api):
    migration = (Path(__file__).resolve().parents[2] / "db/migrations/001_wallet_safety.sql").read_text()
    # This fixture owns a unique schema; simulate the old account schema only.
    with api[1].begin() as conn:
        conn.execute(text("DROP TABLE idempotency_records"))
        conn.execute(text("DROP INDEX uq_platform_account_type_currency"))
        conn.execute(text("ALTER TABLE accounts DROP CONSTRAINT ck_account_nonnegative"))
    raw = api[1].raw_connection()
    try:
        with raw.cursor() as cursor:
            cursor.execute(migration)
            cursor.execute(migration)
        raw.commit()
    finally:
        raw.close()
    with api[1].connect() as conn:
        assert conn.execute(text("SELECT to_regclass('idempotency_records')")).scalar_one()
        assert conn.execute(text("SELECT to_regclass('uq_platform_account_type_currency')")).scalar_one()


def test_stale_transaction_cannot_be_posted_twice(wallet, database):
    async def exercise():
        sessions = async_sessionmaker(database[1], expire_on_commit=False, autoflush=False)
        async with sessions() as db:
            external = await get_or_create_account(db, AccountType.external_gateway)
            txn = await LedgerService(db).start_transaction(type=TransactionType.deposit, amount=Decimal("10"))
            txn_id = txn.id
            await db.commit()
        barrier = asyncio.Barrier(2)

        async def move():
            async with sessions() as db:
                txn = await db.get(Transaction, txn_id)
                account = await get_or_create_account(db, AccountType.user_wallet, wallet["users"][0])
                external = await get_or_create_account(db, AccountType.external_gateway)
                await barrier.wait()
                try:
                    await LedgerService(db).post_entries(txn, [(external, "D", 10), (account, "C", 10)])
                    await db.commit()
                    return "posted"
                except ValueError:
                    await db.rollback()
                    return "rejected"

        return await asyncio.gather(move(), move())

    assert sorted(asyncio.run(exercise())) == ["posted", "rejected"]
    assert balance(wallet) == 10
    reconcile(wallet)


@pytest.mark.parametrize("same_claim", [True, False])
def test_claim_payouts_cannot_pay_twice_or_overdraw_coverage(wallet, database, same_claim):
    wallet["fund"](100)

    async def fund_coverage():
        async with async_sessionmaker(database[1], expire_on_commit=False)() as db:
            a = await get_or_create_account(db, AccountType.user_wallet, wallet["users"][0])
            b = await get_or_create_account(db, AccountType.user_insurance, wallet["users"][0])
            ledger = LedgerService(db)
            txn = await ledger.start_transaction(type=TransactionType.insurance_contribution, amount=Decimal("10"))
            await ledger.post_entries(txn, [(a, "D", 10), (b, "C", 10)])
            await db.commit()

    asyncio.run(fund_coverage())
    with Session(wallet["api"][1]) as db:
        db.get(User, wallet["users"][2]).role = UserRole.admin
        claims = []
        for _ in range(1 if same_claim else 2):
            device = Device(user_id=wallet["users"][0], device_type=DeviceType.phone,
                            estimated_value=100, status=DeviceStatus.lost)
            db.add(device)
            db.flush()
            claim = InsuranceClaim(device_id=device.id, user_id=wallet["users"][0],
                                   claim_type="lost", requested_amount=10)
            db.add(claim)
            db.flush()
            claims.append(str(claim.id))
        db.commit()
    if same_claim: claims.append(claims[0])
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda claim: wallet["api"][0].post(
            f"/api/admin/claims/{claim}/review", json={"approve": True}, headers=wallet["headers"][2]
        ), claims))
    assert sorted(r.status_code for r in responses) == [200, 400], [r.text for r in responses]
    assert balance(wallet, kind=AccountType.user_insurance) == 0
    assert balance(wallet) == 100
    reconcile(wallet)


@pytest.mark.parametrize("kind", [AccountType.user_reward, AccountType.platform_revenue])
def test_concurrent_provisioning_returns_one_account(wallet, database, kind):
    owner = wallet["users"][0] if kind == AccountType.user_reward else None
    with Session(wallet["api"][1]) as db:
        existing = db.execute(select(Account).where(Account.user_id == owner, Account.account_type == kind)).scalar_one_or_none()
        if existing: db.delete(existing)
        db.commit()

    async def exercise():
        async def provision():
            async with async_sessionmaker(database[1], expire_on_commit=False)() as db:
                account = await get_or_create_account(db, kind, owner)
                await db.commit()
                return account.id
        return await asyncio.gather(*(provision() for _ in range(6)))

    assert len(set(asyncio.run(exercise()))) == 1
    reconcile(wallet)
