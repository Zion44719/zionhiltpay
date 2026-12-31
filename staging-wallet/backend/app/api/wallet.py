from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, status, Request, Query
from sqlalchemy import select, or_, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import settings
from app.core.limiter import limiter
from app.models.user import User
from app.models.account import Account, AccountType
from app.models.transaction import Transaction, TransactionType, TransactionStatus
from app.services.config import get_platform_config as _get_config
from app.schemas.wallet import (
    WalletBalanceOut, DepositRequest, TransferRequest, WithdrawRequest,
    TransactionOut, TransactionListOut,
)
from app.services.ledger import LedgerService, get_or_create_account, InsufficientFundsError, q2
from app.services.rewards import compute_fee_split
from app.services.fraud import evaluate_transaction, persist_flags
from app.services.payment_gateway import payment_gateway
from app.services.audit import log_action
from app.services.pin_service import authorize_pin
from app.services.payment_postings import fee_entries as _fee_entries
from app.services.payment_intents import queue_payment, payment_summary
from app.services.idempotency import (IdempotencyKey, request_hash, replay_existing, begin_request, finish_request)
from app.api.deps import get_current_user, get_client_ip

router = APIRouter(prefix="/api/wallet", tags=["wallet"])


def transaction_view(txn, user):
    incoming = (txn.type in (TransactionType.deposit, TransactionType.reward_credit, TransactionType.insurance_claim_payout) or
                (txn.type == TransactionType.transfer and txn.counterparty_user_id == user.id) or
                (txn.type == TransactionType.reversal and (txn.meta or {}).get("reversal_of") == "withdraw"))
    return TransactionOut.model_validate(txn).model_copy(update={"direction": "incoming" if incoming else "outgoing"})


@router.get("/balance", response_model=WalletBalanceOut)
async def get_balance(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    kinds = (AccountType.user_wallet, AccountType.user_reward, AccountType.user_insurance)
    for kind in kinds:
        await get_or_create_account(db, kind, user.id)
    # Read the three values in one statement/snapshot, rather than combining
    # balances observed on opposite sides of a concurrent payment commit.
    accounts = (await db.execute(select(Account).where(
        Account.user_id == user.id, Account.currency == "NGN", Account.account_type.in_(kinds)
    ).execution_options(populate_existing=True))).scalars().all()
    balances = {account.account_type: account.balance for account in accounts}
    await db.commit()
    return WalletBalanceOut(
        wallet_balance=float(balances[AccountType.user_wallet] - next(a.reserved_balance for a in accounts if a.account_type == AccountType.user_wallet)),
        ledger_balance=float(balances[AccountType.user_wallet]),
        reserved_balance=float(next(a.reserved_balance for a in accounts if a.account_type == AccountType.user_wallet)),
        reward_balance=float(balances[AccountType.user_reward]),
        insurance_balance=float(balances[AccountType.user_insurance]),
    )


async def _begin_payment(db, request, user, key, operation, payload, *, pin=None):
    fingerprint = request_hash(payload)
    cached = await replay_existing(db, user.id, key, operation, fingerprint)
    if cached is not None:
        # Authentication is required, but a replay moves no money and does not
        # require the old PIN again (it may have changed since the original).
        return None, cached
    if pin is not None:
        await authorize_pin(db, user.id, pin, ip_address=get_client_ip(request))
    return await begin_request(db, user.id, key, operation, fingerprint)


async def _reject_payment(db, request, user, record, txn, detail, status_code, action):
    await log_action(db, action, actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="transaction", entity_id=str(txn.id), ip_address=get_client_ip(request))
    return await finish_request(db, record, transaction=txn, detail=detail, status_code=status_code)


@router.post("/deposit", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_AUTH)
async def deposit(request: Request, payload: DepositRequest, idempotency_key: IdempotencyKey,
                  db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """Simulated funding; the key/result commit atomically with the credit."""
    record, cached = await _begin_payment(db, request, user, idempotency_key, "deposit", payload)
    if cached is not None:
        return cached
    amount = q2(payload.amount)
    ledger = LedgerService(db)
    txn = await ledger.start_transaction(
        type=TransactionType.deposit, initiator_user_id=user.id, amount=amount,
        narration=payload.narration or "Wallet funding", ip_address=get_client_ip(request),
    )
    if settings.PAYMENT_PROVIDER == "paystack":
        payment = await queue_payment(db, user, txn, "deposit")
        return await finish_request(db, record, transaction=txn, status_code=202,
                                    response_body=payment_summary(payment, txn))
    gw = await payment_gateway.initiate_deposit(float(amount), user_reference=str(user.id))
    txn.gateway_reference = gw.gateway_reference
    txn.meta = {"gateway_message": gw.message}
    if not gw.success:
        await ledger.fail(txn, reason=gw.message)
        return await _reject_payment(db, request, user, record, txn, gw.message, 402, "DEPOSIT_FAILED")
    external = await get_or_create_account(db, AccountType.external_gateway)
    wallet = await get_or_create_account(db, AccountType.user_wallet, user.id)
    await ledger.post_entries(txn, [(external, "D", amount), (wallet, "C", amount)])
    await log_action(db, "DEPOSIT_COMPLETED", actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="transaction", entity_id=str(txn.id), ip_address=get_client_ip(request))
    return await finish_request(db, record, transaction=txn)


@router.post("/transfer", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_PIN)
async def transfer(request: Request, payload: TransferRequest, idempotency_key: IdempotencyKey,
                   db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    record, cached = await _begin_payment(db, request, user, idempotency_key, "transfer", payload, pin=payload.pin)
    if cached is not None:
        return cached
    recipient = (await db.execute(select(User).where(or_(
        User.email == payload.recipient_identifier, User.phone_number == payload.recipient_identifier
    )))).scalar_one_or_none()
    if recipient is None:
        raise HTTPException(404, "Recipient not found")
    if recipient.id == user.id:
        raise HTTPException(400, "Cannot transfer to your own account")
    if recipient.is_frozen or not recipient.is_active:
        raise HTTPException(400, "Recipient account cannot receive funds")
    amount = q2(payload.amount)
    cfg = await _get_config(db)
    split = compute_fee_split(amount=amount, fee_rate=cfg.transaction_fee_rate,
                              reward_rate=cfg.reward_rate, insurance_rate=cfg.insurance_contribution_rate)
    fraud = await evaluate_transaction(db, user, amount, "transfer")
    ledger = LedgerService(db)
    txn = await ledger.start_transaction(
        type=TransactionType.transfer, initiator_user_id=user.id, counterparty_user_id=recipient.id,
        amount=amount, fee_amount=split.fee_amount, reward_amount=split.reward_amount,
        insurance_contribution=split.insurance_contribution,
        narration=payload.narration or f"Transfer to {recipient.full_name}", ip_address=get_client_ip(request),
    )
    if fraud.has_flags:
        await persist_flags(db, user.id, txn.id, fraud)
    if fraud.blocking:
        txn.status = TransactionStatus.flagged
        return await _reject_payment(db, request, user, record, txn,
                                     "Transaction blocked pending fraud review. Contact support.", 403,
                                     "TRANSACTION_BLOCKED_FRAUD")
    sender_wallet = await get_or_create_account(db, AccountType.user_wallet, user.id)
    recipient_wallet = await get_or_create_account(db, AccountType.user_wallet, recipient.id)
    entries = [(sender_wallet, "D", q2(amount + split.fee_amount)), (recipient_wallet, "C", amount)]
    entries.extend(await _fee_entries(db, user.id, split))
    try:
        await ledger.post_entries(txn, entries)
    except InsufficientFundsError:
        await ledger.fail(txn, reason="Insufficient wallet balance to cover amount + fee")
        return await _reject_payment(db, request, user, record, txn,
                                     "Insufficient wallet balance to cover amount + fee", 400, "TRANSFER_FAILED")
    await log_action(db, "TRANSFER_COMPLETED", actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="transaction", entity_id=str(txn.id), ip_address=get_client_ip(request))
    return await finish_request(db, record, transaction=txn)


@router.post("/withdraw", response_model=TransactionOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_PIN)
async def withdraw(request: Request, payload: WithdrawRequest, idempotency_key: IdempotencyKey,
                   db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    record, cached = await _begin_payment(db, request, user, idempotency_key, "withdraw", payload, pin=payload.pin)
    if cached is not None:
        return cached
    amount = q2(payload.amount)
    cfg = await _get_config(db)
    split = compute_fee_split(amount=amount, fee_rate=Decimal("0"), reward_rate=cfg.reward_rate / 2,
                              insurance_rate=cfg.insurance_contribution_rate, flat_fee=cfg.withdrawal_fee_flat)
    fraud = await evaluate_transaction(db, user, amount, "withdrawal")
    ledger = LedgerService(db)
    txn = await ledger.start_transaction(
        type=TransactionType.withdrawal, initiator_user_id=user.id, amount=amount,
        fee_amount=split.fee_amount, reward_amount=split.reward_amount,
        insurance_contribution=split.insurance_contribution,
        narration=payload.narration or "Withdrawal to bank account", ip_address=get_client_ip(request),
        metadata={"bank_account_number_last4": (payload.bank_account_number or "")[-4:], "bank_code": payload.bank_code},
    )
    if fraud.has_flags:
        await persist_flags(db, user.id, txn.id, fraud)
    if fraud.blocking:
        txn.status = TransactionStatus.flagged
        return await _reject_payment(db, request, user, record, txn,
                                     "Transaction blocked pending fraud review. Contact support.", 403,
                                     "TRANSACTION_BLOCKED_FRAUD")
    if settings.PAYMENT_PROVIDER == "paystack":
        try:
            payment = await queue_payment(db, user, txn, "withdraw", beneficiary_id=payload.beneficiary_id)
        except InsufficientFundsError:
            await ledger.fail(txn, reason="Insufficient wallet balance to cover amount + fee")
            return await _reject_payment(db, request, user, record, txn,
                                         "Insufficient wallet balance to cover amount + fee", 400, "WITHDRAWAL_FAILED")
        return await finish_request(db, record, transaction=txn, status_code=202,
                                    response_body=payment_summary(payment, txn))
    if not payload.bank_account_number or not payload.bank_code:
        raise HTTPException(400, "Bank details are required for mock withdrawals")
    wallet = await get_or_create_account(db, AccountType.user_wallet, user.id)
    external = await get_or_create_account(db, AccountType.external_gateway)
    total = q2(amount + split.fee_amount)
    entries = [(wallet, "D", total), (external, "C", amount)]
    entries.extend(await _fee_entries(db, user.id, split))
    # Current mock payout is synchronous. Hold the complete account set until
    # commit so competing debits cannot spend the checked funds. A real adapter
    # must replace this with durable reservations and asynchronous settlement.
    await ledger.lock_accounts([account for account, _, _ in entries])
    if wallet.balance - wallet.reserved_balance < total:
        await ledger.fail(txn, reason="Insufficient wallet balance to cover amount + fee")
        return await _reject_payment(db, request, user, record, txn,
                                     "Insufficient wallet balance to cover amount + fee", 400, "WITHDRAWAL_FAILED")
    gw = await payment_gateway.initiate_withdrawal(
        float(amount), payload.bank_account_number, payload.bank_code, user_reference=str(user.id)
    )
    txn.gateway_reference = gw.gateway_reference
    if not gw.success:
        await ledger.fail(txn, reason=gw.message)
        return await _reject_payment(db, request, user, record, txn, gw.message, 402, "WITHDRAWAL_FAILED")
    await ledger.post_entries(txn, entries)
    await log_action(db, "WITHDRAWAL_COMPLETED", actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="transaction", entity_id=str(txn.id), ip_address=get_client_ip(request))
    return await finish_request(db, record, transaction=txn)


@router.get("/transactions", response_model=TransactionListOut)
async def list_transactions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    base_stmt = select(Transaction).where(
        or_(Transaction.initiator_user_id == user.id, Transaction.counterparty_user_id == user.id)
    ).order_by(Transaction.created_at.desc())

    count_stmt = select(func.count()).select_from(base_stmt.subquery())
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = base_stmt.offset((page - 1) * page_size).limit(page_size)
    result = await db.execute(stmt)
    items = result.scalars().all()

    return TransactionListOut(items=[transaction_view(txn, user) for txn in items], total=total, page=page, page_size=page_size)


@router.get("/transactions/{transaction_id}", response_model=TransactionOut)
async def get_transaction(transaction_id: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    result = await db.execute(select(Transaction).where(Transaction.id == transaction_id))
    txn = result.scalar_one_or_none()
    if txn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Transaction not found")
    if str(txn.initiator_user_id) != str(user.id) and str(txn.counterparty_user_id) != str(user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not authorized to view this transaction")
    return transaction_view(txn, user)
