"""Fail closed when a development/test wallet database is pointed at live funds."""
from sqlalchemy import select, func, case, or_

from app.core.config import settings
from app.models.account import Account, AccountType
from app.models.payment import PaymentIntent
from app.models.transaction import Transaction, TransactionType, TransactionStatus, LedgerEntry


async def ledger_discrepancies(db):
    return (await db.execute(select(Account.id).outerjoin(LedgerEntry, LedgerEntry.account_id == Account.id)
        .group_by(Account.id).having(Account.balance != func.coalesce(func.sum(case(
            (LedgerEntry.direction == "C", LedgerEntry.amount), else_=-LedgerEntry.amount)), 0)))).scalars().all()


async def reservation_discrepancies(db):
    expected = select(PaymentIntent.user_id, func.sum(PaymentIntent.reserved_amount).label("total")).group_by(PaymentIntent.user_id).subquery()
    return (await db.execute(select(Account.id).outerjoin(expected, expected.c.user_id == Account.user_id).where(
        Account.account_type == AccountType.user_wallet, Account.reserved_balance != func.coalesce(expected.c.total, 0)
    ))).scalars().all()


async def validate_live_database(db):
    if settings.PAYMENT_PROVIDER != "paystack" or settings.PAYSTACK_MODE != "live": return
    bad_funding = (await db.execute(select(Transaction.id).outerjoin(
        PaymentIntent, PaymentIntent.transaction_id == Transaction.id
    ).where(Transaction.type == TransactionType.deposit,
            Transaction.status.in_([TransactionStatus.completed, TransactionStatus.reversed]),
            or_(PaymentIntent.id.is_(None), PaymentIntent.mode != "live")).limit(1))).first()
    test_holds = (await db.execute(select(PaymentIntent.id).where(
        PaymentIntent.mode != "live", PaymentIntent.reserved_amount > 0
    ).limit(1))).first()
    if bad_funding or test_holds:
        raise ValueError("Live payments require a separate database containing only verified live funding")
    if await ledger_discrepancies(db) or await reservation_discrepancies(db):
        raise ValueError("Resolve account/ledger discrepancies before enabling live payments")
