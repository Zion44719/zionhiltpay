import uuid
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select

from app.core.config import settings
from app.models.account import AccountType
from app.models.payment import Beneficiary, PaymentIntent
from app.schemas.wallet import TransactionOut
from app.services.ledger import get_or_create_account, LedgerService, InsufficientFundsError
from app.services.payment_postings import minor_amount


def payment_summary(payment, transaction):
    return {**TransactionOut.model_validate(transaction).model_dump(mode="json"),
            "payment_id": str(payment.id), "payment_status": payment.status,
            "operation": payment.operation, "checkout_url": payment.checkout_url,
            "reserved_amount": str(payment.reserved_amount), "last_error": payment.last_error,
            "blocked_reason": payment.blocked_reason,
            "can_cancel": (payment.operation == "withdraw" and payment.status == "blocked" and
                           payment.blocked_reason == "provider_payouts_not_enabled" and
                           not payment.submission_uncertain and payment.provider_status is None and
                           payment.reserved_amount > 0)}


async def queue_payment(db, user, txn, operation, *, beneficiary_id=None):
    if operation == "withdraw":
        beneficiary = (await db.execute(select(Beneficiary).where(
            Beneficiary.id == beneficiary_id, Beneficiary.user_id == user.id,
            Beneficiary.mode == settings.PAYSTACK_MODE,
        ))).scalar_one_or_none()
        if beneficiary is None:
            raise HTTPException(400, "Confirm a bank beneficiary before withdrawing")
        txn.meta = {**(txn.meta or {}), "bank_account_number_last4": beneficiary.account_last4, "bank_code": beneficiary.bank_code}
    total = txn.amount + txn.fee_amount if operation == "withdraw" else Decimal("0")
    payment = PaymentIntent(user_id=user.id, transaction_id=txn.id, beneficiary_id=beneficiary_id,
                            operation=operation, mode=settings.PAYSTACK_MODE,
                            provider_reference="zhp-" + uuid.uuid4().hex,
                            amount_minor=minor_amount(txn.amount), currency=txn.currency, reserved_amount=total)
    if operation == "withdraw":
        wallet = await get_or_create_account(db, AccountType.user_wallet, user.id)
        await LedgerService(db).lock_accounts([wallet])
        if wallet.balance - wallet.reserved_balance < total:
            raise InsufficientFundsError("Insufficient wallet balance to cover amount + fee")
        wallet.reserved_balance += total
    db.add(payment)
    await db.flush()
    txn.meta = {**(txn.meta or {}), "payment_id": str(payment.id)}
    return payment
