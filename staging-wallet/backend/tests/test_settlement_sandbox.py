"""Synthetic settlement/statement evidence in disposable PostgreSQL schemas.

The production reconciler, payment worker, ledger and admin API are exercised.
Only the provider transport is replaced; no external bank receipt is claimed.
"""
import asyncio
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.account import Account, AccountType
from app.models.payment import ReconciliationRun, SettlementReport
from app.models.transaction import LedgerEntry, Transaction
from app.services.paystack import ProviderError
from app.services.payment_worker import utcnow
from app.services.reconciliation import SettlementReconciler
from test_payment_recovery import real
from test_wallet_safety import wallet, balance, reconcile


def synthetic_settlement(real, provider_id=900001, amounts=(100, 50), fees=(150, 75)):
    assert settings.PAYSTACK_MODE == 'test'
    items = []
    for amount, fee in zip(amounts, fees):
        payment = real['queue']('deposit', amount)
        real['step'](payment)
        reference = real['snapshot'](payment).provider_reference
        remote = real['gateway'].remote[reference]
        remote.update(status='success', fees=fee)
        items.append(deepcopy(remote))
    gross = sum(item['amount'] for item in items)
    fee = sum(item['fees'] for item in items)
    header = {'id': provider_id, 'domain': 'test', 'currency': 'NGN', 'status': 'success',
              'total_processed': gross, 'total_fees': fee, 'effective_amount': gross-fee,
              'deductions': None}
    real['gateway'].headers = [header]
    real['gateway'].items[provider_id] = items
    return header, items


def run_admin_job(real):
    client = real['api'][0]
    queued = client.post('/api/admin/reconciliation/runs', headers=real['headers'][2], json={
        'start_at': (utcnow()-timedelta(days=1)).isoformat(), 'end_at': utcnow().isoformat()})
    assert queued.status_code == 202, queued.text
    run_id = uuid.UUID(queued.json()['id'])
    asyncio.run(SettlementReconciler(real['sessions'], real['gateway']).run(run_id=run_id))
    with Session(real['api'][1]) as db:
        run = db.get(ReconciliationRun, run_id)
        assert run.status == 'completed' and run.report_count == 1 and run.last_error is None
    return run_id


def report(real, provider_id=900001):
    with Session(real['api'][1]) as db:
        return db.execute(select(SettlementReport).where(SettlementReport.provider_id == str(provider_id))).scalar_one()


def receive(real, report_id, amount=14775, reference='SYNTHETIC-STATEMENT-001', user=2):
    return real['api'][0].post(f'/api/admin/settlements/{report_id}/bank-receipt',
        headers=real['headers'][user], json={'amount_minor': amount, 'bank_reference': reference})


def bank_balance(real):
    with Session(real['api'][1]) as db:
        value = db.execute(select(Account.balance).where(Account.account_type == AccountType.bank_settlement)).scalar_one_or_none()
        # The ledger stores credits minus debits for every account. Bank assets
        # have a debit balance; expose their positive receipt total here.
        return -(value or Decimal('0'))


@pytest.fixture
def matched(real):
    header, items = synthetic_settlement(real)
    run_id = run_admin_job(real)
    return real, header, items, run_id


def test_synthetic_settlement_to_admin_receipt_posts_exact_net_once(matched):
    real, header, items, run_id = matched
    settled = report(real)
    assert (settled.status, settled.item_count, settled.matched_count) == ('matched', 2, 2)
    assert (settled.gross_minor, settled.fees_minor, settled.net_minor) == (15000, 225, 14775)
    assert settled.discrepancies == [] and settled.bank_transaction_id is None
    assert balance(real) == Decimal('1150') and bank_balance(real) == 0
    client = real['api'][0]
    listing = client.get('/api/admin/settlements', headers=real['headers'][2])
    assert listing.status_code == 200 and listing.json()[0]['matched_count'] == 2
    first = receive(real, settled.id)
    replay = receive(real, settled.id)
    assert first.status_code == replay.status_code == 200
    assert first.json() == replay.json()
    assert bank_balance(real) == Decimal('147.75') and balance(real) == Decimal('1150')
    with Session(real['api'][1]) as db:
        tx = db.get(Transaction, uuid.UUID(first.json()['transaction_id']))
        assert tx.amount == Decimal('147.75')
        assert tx.meta['settlement_report_id'] == str(settled.id)
        assert tx.meta['confirmed_by'] == str(real['users'][2])
        legs = db.execute(select(LedgerEntry).where(LedgerEntry.transaction_id == tx.id)).scalars().all()
        assert len(legs) == 2 and {leg.direction for leg in legs} == {'D', 'C'}
    run_admin_job(real)
    assert report(real).bank_transaction_id == tx.id
    assert bank_balance(real) == Decimal('147.75') and balance(real) == Decimal('1150')
    reconcile(real)


def test_concurrent_identical_receipts_book_one_bank_transaction(matched):
    real, *_ = matched
    settled = report(real)
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: receive(real, settled.id), range(4)))
    assert [response.status_code for response in responses] == [200]*4
    assert len({response.json()['transaction_id'] for response in responses}) == 1
    assert bank_balance(real) == Decimal('147.75')
    reconcile(real)


@pytest.mark.parametrize('amount,status', [(14774,409),(14776,409),(0,422),(-1,422),
    (14775.0,422),('14775',422),(True,422)])
def test_bank_receipt_requires_exact_positive_integer_net(matched, amount, status):
    real, *_ = matched
    assert receive(real, report(real).id, amount=amount).status_code == status
    assert report(real).bank_transaction_id is None and bank_balance(real) == 0
    reconcile(real)


def test_non_admin_cannot_confirm_synthetic_bank_receipt(matched):
    real, *_ = matched
    assert receive(real, report(real).id, user=0).status_code == 403
    assert bank_balance(real) == 0 and report(real).bank_transaction_id is None


def test_changed_receipt_replay_cannot_book_another_bank_transaction(matched):
    real, *_ = matched
    settled = report(real)
    first = receive(real, settled.id)
    assert first.status_code == 200
    assert receive(real, settled.id, amount=14774).status_code == 409
    assert receive(real, settled.id, reference='SYNTHETIC-DIFFERENT-RECEIPT').status_code == 409
    assert bank_balance(real) == Decimal('147.75')
    reconcile(real)


def test_bank_reference_cannot_be_reused_across_distinct_settlements(matched):
    real, *_ = matched
    assert receive(real, report(real).id).status_code == 200
    synthetic_settlement(real, provider_id=900002, amounts=(25,), fees=(100,))
    run_admin_job(real)
    second = report(real, 900002)
    assert second.status == 'matched'
    assert receive(real, second.id, amount=2400).status_code == 409
    assert report(real, 900002).bank_transaction_id is None
    assert bank_balance(real) == Decimal('147.75')
    assert receive(real, second.id, amount=2400, reference='SYNTHETIC-STATEMENT-002').status_code == 200
    assert bank_balance(real) == Decimal('171.75')
    reconcile(real)


@pytest.mark.parametrize('scenario', ['pending', 'totals', 'deduction', 'duplicate_item',
                                     'unknown_reference', 'fee_mismatch', 'item_currency'])
def test_unmatched_or_pending_settlements_cannot_authorize_bank_receipts(real, scenario):
    header, items = synthetic_settlement(real)
    if scenario == 'pending': header['status'] = 'pending'
    elif scenario == 'totals': header['effective_amount'] -= 1
    elif scenario == 'deduction': header['deductions'] = {'synthetic_adjustment': 1}
    elif scenario == 'duplicate_item': items.append(deepcopy(items[0]))
    elif scenario == 'unknown_reference': items[0]['reference'] = 'synthetic-unknown-reference'
    elif scenario == 'fee_mismatch': items[0]['fees'] += 1
    elif scenario == 'item_currency': items[0]['currency'] = 'USD'
    run_admin_job(real)
    settled = report(real)
    assert settled.status == ('pending' if scenario == 'pending' else 'needs_review')
    if scenario != 'pending': assert settled.discrepancies
    assert receive(real, settled.id).status_code == 409 and bank_balance(real) == 0
    reconcile(real)


@pytest.mark.parametrize('field,value', [('domain','live'),('currency','USD')])
def test_test_mode_refuses_other_mode_or_currency_settlement(real, field, value):
    header, _ = synthetic_settlement(real)
    header[field] = value
    with pytest.raises(ProviderError):
        asyncio.run(SettlementReconciler(real['sessions'], real['gateway']).run())
    with Session(real['api'][1]) as db:
        assert db.execute(select(ReconciliationRun)).scalar_one().status == 'failed'
        assert db.execute(select(SettlementReport)).scalars().all() == []
    assert settings.PAYSTACK_MODE == 'test' and balance(real) == 1000 and bank_balance(real) == 0


def test_changed_settlement_after_receipt_requires_review_without_rebooking(matched):
    real, header, items, _ = matched
    before = report(real)
    assert receive(real, before.id).status_code == 200
    transaction_id = report(real).bank_transaction_id
    header['effective_amount'] -= 1
    run_admin_job(real)
    after = report(real)
    assert after.status == 'needs_review' and after.net_minor == 14775
    assert after.discrepancies == [{'code':'settlement_changed_after_receipt'}]
    assert after.bank_transaction_id == transaction_id and bank_balance(real) == Decimal('147.75')
    reconcile(real)


def test_stale_settlement_observation_cannot_replace_newer_match(matched):
    real, header, items, _ = matched
    before = report(real)
    header['status'] = 'pending'
    asyncio.run(SettlementReconciler(real['sessions'], real['gateway']).report(
        header, items, observed_at=before.checked_at-timedelta(seconds=1)))
    after = report(real)
    assert after.status == 'matched' and after.checked_at == before.checked_at
    assert after.bank_transaction_id is None and bank_balance(real) == 0


@pytest.mark.parametrize('drift', ['ledger', 'reservation'])
def test_local_ledger_or_reservation_drift_blocks_bank_receipt(matched, drift):
    real, *_ = matched
    with Session(real['api'][1]) as db:
        account = db.execute(select(Account).where(Account.user_id == real['users'][0],
            Account.account_type == AccountType.user_wallet)).scalar_one()
        if drift == 'ledger': account.balance += 1
        else: account.reserved_balance += 1
        db.commit()
    assert receive(real, report(real).id).status_code == 409
    assert report(real).bank_transaction_id is None and bank_balance(real) == 0
