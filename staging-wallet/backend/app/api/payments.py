from datetime import datetime, timedelta
import hashlib
import hmac
import json
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.api.deps import get_current_user, get_current_admin
from app.core.config import settings
from app.core.database import get_db, AsyncSessionLocal
from app.core.limiter import limiter
from app.models.payment import Beneficiary, PaymentIntent, PaymentEvent, ReconciliationIssue, SettlementReport, ReconciliationRun
from app.models.transaction import Transaction
from app.models.user import User
from app.services.audit import log_action
from app.services.payment_intents import payment_summary
from app.services.payment_worker import utcnow, issue
from app.services.paystack import paystack, verify_webhook, ProviderError
from app.services.reconciliation import confirm_bank_receipt

router = APIRouter(tags=["payments"])


def get_gateway():
    if settings.PAYMENT_PROVIDER != "paystack":
        raise HTTPException(409, "Paystack is not enabled")
    return paystack


class BeneficiaryRequest(BaseModel):
    account_number: str = Field(pattern=r"^[0-9]{10}$")
    bank_code: str = Field(pattern=r"^[0-9]{3,10}$")


class ReconciliationRequest(BaseModel):
    start_at: datetime
    end_at: datetime


class BankReceiptRequest(BaseModel):
    amount_minor: int = Field(gt=0, strict=True)
    bank_reference: str = Field(min_length=5, max_length=120)


class CancelWithdrawalRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


@router.get("/api/payments/config")
async def payment_config(user=Depends(get_current_user)):
    return {"provider": settings.PAYMENT_PROVIDER, "mode": settings.PAYSTACK_MODE, "currency": "NGN"}


@router.get("/api/payments/banks")
async def banks(user=Depends(get_current_user), gateway=Depends(get_gateway)):
    try:
        return await gateway.banks()
    except ProviderError:
        raise HTTPException(502, "Unable to load banks. Please try again.") from None


@router.post("/api/payments/beneficiaries", status_code=201)
@limiter.limit(settings.RATE_LIMIT_AUTH)
async def create_beneficiary(request: Request, payload: BeneficiaryRequest, db=Depends(get_db),
                             user=Depends(get_current_user), gateway=Depends(get_gateway)):
    fingerprint = hmac.new(settings.PAYSTACK_SECRET_KEY.get_secret_value().encode(),
        f"{user.id}:{payload.bank_code}:{payload.account_number}".encode(), hashlib.sha256).hexdigest()
    query = select(Beneficiary).where(Beneficiary.user_id == user.id, Beneficiary.mode == settings.PAYSTACK_MODE,
                                     Beneficiary.fingerprint == fingerprint)
    beneficiary = (await db.execute(query)).scalar_one_or_none()
    if beneficiary is None:
        try:
            code, name = await gateway.create_recipient(payload.account_number, payload.bank_code)
        except ProviderError:
            raise HTTPException(502, "Unable to confirm this bank account. Check the details and try again.") from None
        await db.execute(insert(Beneficiary).values(user_id=user.id, mode=settings.PAYSTACK_MODE,
            fingerprint=fingerprint, recipient_code=code, account_name=name,
            account_last4=payload.account_number[-4:], bank_code=payload.bank_code,
        ).on_conflict_do_nothing(index_elements=["user_id", "mode", "fingerprint"]))
        beneficiary = (await db.execute(query)).scalar_one()
        await log_action(db, "BANK_BENEFICIARY_CONFIRMED", actor_user_id=str(user.id), entity_type="beneficiary", entity_id=str(beneficiary.id))
        await db.commit()
    return {"id": str(beneficiary.id), "account_name": beneficiary.account_name,
            "account_last4": beneficiary.account_last4, "bank_code": beneficiary.bank_code}


@router.get("/api/payments")
async def my_payments(db=Depends(get_db), user=Depends(get_current_user)):
    payments = (await db.execute(select(PaymentIntent).where(PaymentIntent.user_id == user.id)
                                .order_by(PaymentIntent.created_at.desc()).limit(100))).scalars().all()
    return [payment_summary(p, await db.get(Transaction, p.transaction_id)) for p in payments]


@router.get("/api/payments/{payment_id}")
async def get_payment(payment_id: uuid.UUID, db=Depends(get_db), user=Depends(get_current_user)):
    payment = (await db.execute(select(PaymentIntent).where(PaymentIntent.id == payment_id,
                                                         PaymentIntent.user_id == user.id))).scalar_one_or_none()
    if payment is None: raise HTTPException(404, "Payment not found")
    return payment_summary(payment, await db.get(Transaction, payment.transaction_id))


@router.post("/api/payments/webhooks/paystack")
async def webhook(request: Request, db=Depends(get_db)):
    if settings.PAYMENT_PROVIDER != "paystack": raise HTTPException(404, "Not found")
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > 1024 * 1024: raise HTTPException(413, "Webhook body too large")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not verify_webhook(raw, request.headers): raise HTTPException(401, "Invalid webhook signature")
    try:
        event = json.loads(raw)
        if not isinstance(event, dict) or not isinstance(event.get("event"), str): raise ValueError
        data = event.get("data") or {}
        if not isinstance(data, dict): raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(400, "Invalid event") from None
    kind = event["event"][:80]
    reference = data.get("reference") or ((data.get("transaction") or {}).get("reference") if isinstance(data.get("transaction"), dict) else None)
    reference = reference[:80] if isinstance(reference, str) else None
    digest = hashlib.sha256(settings.PAYSTACK_MODE.encode() + b":" + raw).hexdigest()
    event_id = (await db.execute(insert(PaymentEvent).values(mode=settings.PAYSTACK_MODE, digest=digest,
        event_type=kind, provider_reference=reference).on_conflict_do_nothing(index_elements=["digest"])
        .returning(PaymentEvent.id))).scalar_one_or_none()
    if event_id and reference:
        payment = (await db.execute(select(PaymentIntent).where(PaymentIntent.mode == settings.PAYSTACK_MODE,
            PaymentIntent.provider_reference == reference).with_for_update())).scalar_one_or_none()
        if payment:
            payment.next_attempt_at = utcnow()
            if "dispute" in kind:
                await issue(db, payment, "provider_dispute_received")
                user = (await db.execute(select(User).where(User.id == payment.user_id).with_for_update(key_share=True))).scalar_one()
                user.is_frozen, user.freeze_reason = True, "Provider dispute requires review"
        else:
            await issue(db, None, f"unknown_provider_event:{digest}")
    # Acknowledgment follows durable queue/event persistence. Worker verification
    # decides the outcome; event amounts/statuses never authorize ledger writes.
    await db.commit()
    return {"received": True}


@router.get("/api/admin/payments")
async def admin_payments(status: str | None = None, db=Depends(get_db), admin=Depends(get_current_admin)):
    query = select(PaymentIntent).where(PaymentIntent.mode == settings.PAYSTACK_MODE)
    if status: query = query.where(PaymentIntent.status == status)
    payments = (await db.execute(query.order_by(PaymentIntent.updated_at.desc()).limit(100))).scalars().all()
    return [{**payment_summary(p, await db.get(Transaction, p.transaction_id)), "user_id": str(p.user_id),
             "provider_reference": p.provider_reference, "attempts": p.attempts,
             "next_attempt_at": p.next_attempt_at.isoformat()} for p in payments]


@router.post("/api/admin/payments/{payment_id}/retry", status_code=202)
async def retry_payment(payment_id: uuid.UUID, db=Depends(get_db), admin=Depends(get_current_admin)):
    payment = (await db.execute(select(PaymentIntent).where(PaymentIntent.id == payment_id,
        PaymentIntent.mode == settings.PAYSTACK_MODE).with_for_update())).scalar_one_or_none()
    if payment is None: raise HTTPException(404, "Payment not found")
    if payment.status in ("cancelled", "cancel_requested"):
        raise HTTPException(409, "A cancelled withdrawal cannot be retried")
    payment.next_attempt_at = utcnow()
    await log_action(db, "PAYMENT_VERIFICATION_REQUESTED", actor_user_id=str(admin.id), entity_type="payment", entity_id=str(payment.id))
    await db.commit()
    return {"message": "Provider verification queued"}


@router.post("/api/admin/payments/{payment_id}/cancel", status_code=202)
async def cancel_withdrawal(payment_id: uuid.UUID, payload: CancelWithdrawalRequest,
                            db=Depends(get_db), admin=Depends(get_current_admin), gateway=Depends(get_gateway)):
    payment = (await db.execute(select(PaymentIntent).where(PaymentIntent.id == payment_id,
        PaymentIntent.mode == settings.PAYSTACK_MODE).with_for_update())).scalar_one_or_none()
    if payment is None: raise HTTPException(404, "Payment not found")
    if payment.operation != "withdraw": raise HTTPException(409, "Only blocked withdrawals can be cancelled")
    if payment.status in ("cancelled", "cancel_requested"):
        return {"payment_id": str(payment.id), "status": payment.status}
    if payment.lease_until and payment.lease_until > utcnow():
        raise HTTPException(409, "Payment verification is running; try again after it finishes")
    if not payment_summary(payment, await db.get(Transaction, payment.transaction_id))["can_cancel"]:
        raise HTTPException(409, "Cancellation requires a confirmed rejection with no uncertain prior submission")
    payment.status, payment.next_attempt_at = "cancel_requested", utcnow()
    # Fence any expired worker. The cancellation worker verifies remotely before
    # releasing the hold, and never submits a transfer on this path.
    payment.lease_token, payment.lease_until = None, None
    await log_action(db, "WITHDRAWAL_CANCELLATION_REQUESTED", actor_user_id=str(admin.id),
                     actor_role=admin.role, entity_type="payment", entity_id=str(payment.id),
                     details={"reason": payload.reason})
    await db.commit()
    return {"payment_id": str(payment.id), "status": "cancel_requested"}


@router.get("/api/admin/reconciliation/issues")
async def reconciliation_issues(db=Depends(get_db), admin=Depends(get_current_admin)):
    return (await db.execute(select(ReconciliationIssue).order_by(ReconciliationIssue.created_at.desc()).limit(200))).scalars().all()


@router.get("/api/admin/reconciliation/runs")
async def reconciliation_runs(db=Depends(get_db), admin=Depends(get_current_admin)):
    return (await db.execute(select(ReconciliationRun).where(ReconciliationRun.mode == settings.PAYSTACK_MODE)
                            .order_by(ReconciliationRun.created_at.desc()).limit(50))).scalars().all()


@router.post("/api/admin/reconciliation/runs", status_code=202)
async def queue_reconciliation(payload: ReconciliationRequest, db=Depends(get_db), admin=Depends(get_current_admin), gateway=Depends(get_gateway)):
    if (payload.start_at.tzinfo is None or payload.end_at.tzinfo is None or
            payload.start_at >= payload.end_at or payload.end_at > utcnow() + timedelta(minutes=1) or
            payload.start_at < utcnow() - timedelta(days=3 * 365)):
        raise HTTPException(400, "Use a valid timezone-aware interval within the provider's three-year window")
    run = ReconciliationRun(mode=settings.PAYSTACK_MODE, start_at=payload.start_at, end_at=payload.end_at, status="queued")
    db.add(run)
    await db.flush()
    await log_action(db, "SETTLEMENT_RECONCILIATION_REQUESTED", actor_user_id=str(admin.id), entity_type="reconciliation", entity_id=str(run.id))
    await db.commit()
    return {"id": str(run.id), "status": "queued"}


@router.get("/api/admin/settlements")
async def settlements(db=Depends(get_db), admin=Depends(get_current_admin)):
    return (await db.execute(select(SettlementReport).where(SettlementReport.mode == settings.PAYSTACK_MODE)
                            .order_by(SettlementReport.checked_at.desc()).limit(100))).scalars().all()


@router.post("/api/admin/settlements/{report_id}/bank-receipt")
async def bank_receipt(report_id: uuid.UUID, payload: BankReceiptRequest, db=Depends(get_db), admin=Depends(get_current_admin)):
    report = (await db.execute(select(SettlementReport).where(SettlementReport.id == report_id,
        SettlementReport.mode == settings.PAYSTACK_MODE).with_for_update())).scalar_one_or_none()
    if report is None: raise HTTPException(404, "Settlement report not found")
    try:
        transaction_id = await confirm_bank_receipt(db, report, payload.amount_minor, payload.bank_reference, admin.id)
        await log_action(db, "BANK_SETTLEMENT_CONFIRMED", actor_user_id=str(admin.id), entity_type="settlement", entity_id=str(report.id))
        await db.commit()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from None
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "This bank receipt was already assigned to another settlement") from None
    return {"transaction_id": str(transaction_id), "message": "Bank receipt recorded"}
