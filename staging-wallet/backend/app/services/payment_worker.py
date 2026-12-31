"""Durable leased payment work. Network I/O never runs under account locks."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import uuid

from sqlalchemy import select, or_, func
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.models.account import Account, AccountType
from app.models.payment import PaymentIntent, Beneficiary, ReconciliationIssue
from app.models.transaction import Transaction, TransactionType, TransactionStatus, LedgerEntry
from app.models.user import User
from app.services.audit import log_action
from app.services.ledger import LedgerService, get_or_create_account
from app.services.payment_postings import fee_entries
from app.services.paystack import paystack, ProviderError, ProviderNotFound, ProviderPayoutBlocked
from app.services.rewards import FeeSplit


def utcnow():
    return datetime.now(timezone.utc)


async def issue(db, payment, code, details=None):
    key = f"{payment.id}:{code}" if payment else code
    await db.execute(insert(ReconciliationIssue).values(
        issue_key=key, payment_id=payment.id if payment else None, code=code.split(":", 1)[0][:64],
        details=details or {},
    ).on_conflict_do_nothing(index_elements=["issue_key"]))


class PaymentWorker:
    def __init__(self, sessions, gateway=None):
        self.sessions = sessions
        self.gateway = gateway or paystack

    async def claim(self, payment_id=None):
        async with self.sessions() as db:
            now = utcnow()
            stmt = select(PaymentIntent).where(
                PaymentIntent.mode == settings.PAYSTACK_MODE,
                or_(PaymentIntent.lease_until.is_(None), PaymentIntent.lease_until <= now),
            )
            stmt = stmt.where(PaymentIntent.id == payment_id) if payment_id else stmt.where(PaymentIntent.next_attempt_at <= now)
            payment = (await db.execute(stmt.order_by(PaymentIntent.next_attempt_at, PaymentIntent.id)
                                       .limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
            if payment is None: return None
            payment.lease_token = uuid.uuid4()
            payment.lease_until = now + timedelta(seconds=settings.PAYMENT_LEASE_SECONDS)
            payment.attempts += 1
            user = await db.get(User, payment.user_id)
            beneficiary = await db.get(Beneficiary, payment.beneficiary_id) if payment.beneficiary_id else None
            snapshot = SimpleNamespace(**{column.name: getattr(payment, column.name) for column in PaymentIntent.__table__.columns},
                                       email=user.email, recipient_code=beneficiary.recipient_code if beneficiary else None)
            await db.commit()
            return snapshot

    async def owned(self, db, snapshot):
        payment = (await db.execute(select(PaymentIntent).where(PaymentIntent.id == snapshot.id)
                                   .with_for_update().execution_options(populate_existing=True))).scalar_one()
        return payment if payment.lease_token == snapshot.lease_token else None

    def release(self, payment, *, delay=None):
        payment.lease_token = None
        payment.lease_until = None
        payment.updated_at = utcnow()
        payment.next_attempt_at = utcnow() + timedelta(seconds=settings.PAYMENT_POLL_SECONDS if delay is None else delay)

    async def error(self, snapshot, code):
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment:
                payment.last_error = code
                self.release(payment, delay=max(settings.PAYMENT_POLL_SECONDS, min(3600, 2 ** min(payment.attempts, 11))))
                await db.commit()

    async def review(self, snapshot, code):
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment:
                payment.status, payment.last_error = "review", code
                await issue(db, payment, code)
                self.release(payment, delay=3600)
                await db.commit()

    async def before_submit(self, snapshot):
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment is None: return False
            user = (await db.execute(select(User).where(User.id == payment.user_id)
                                    .with_for_update(key_share=True))).scalar_one()
            transaction = await db.get(Transaction, payment.transaction_id)
            if (payment.operation == "withdraw" and
                    (payment.reserved_amount != transaction.amount + transaction.fee_amount or
                     transaction.status != TransactionStatus.processing)):
                payment.status, payment.last_error = "review", "withdrawal_reservation_missing"
                await issue(db, payment, "withdrawal_reservation_missing")
                self.release(payment, delay=3600)
                await db.commit()
                return False
            if payment.operation == "withdraw" and (user.is_frozen or not user.is_active):
                payment.status, payment.last_error = "review", "account_not_eligible"
                await issue(db, payment, "account_not_eligible")
                self.release(payment, delay=3600)
                await db.commit()
                return False
            payment.submission_started_at = payment.submission_started_at or utcnow()
            if payment.operation == "withdraw": payment.submission_uncertain = True
            payment.status = "initializing" if payment.operation == "deposit" else "submitting"
            await db.commit()
            return True

    async def block(self, snapshot, code):
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment:
                payment.status, payment.blocked_reason, payment.last_error = "blocked", code, code
                # A known rejection of this request cannot erase an earlier
                # timeout/crash/legacy attempt that might have been accepted.
                payment.submission_uncertain = snapshot.submission_uncertain
                await issue(db, payment, code)
                await log_action(db, "WITHDRAWAL_PROVIDER_BLOCKED", entity_type="payment", entity_id=str(payment.id),
                                 details={"reason": code, "submission_uncertain": payment.submission_uncertain})
                self.release(payment, delay=3600)
                await db.commit()

    async def cancel_blocked(self, snapshot):
        """Called only after a fresh explicit missing-reference verification."""
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment is None: return
            user = (await db.execute(select(User).where(User.id == payment.user_id).with_for_update(key_share=True))).scalar_one()
            txn = (await db.execute(select(Transaction).where(Transaction.id == payment.transaction_id).with_for_update())).scalar_one()
            wallet = await get_or_create_account(db, AccountType.user_wallet, user.id)
            await LedgerService(db).lock_accounts([wallet])
            holds = (await db.execute(select(func.coalesce(func.sum(PaymentIntent.reserved_amount), 0)).where(
                PaymentIntent.user_id == user.id, PaymentIntent.currency == payment.currency))).scalar_one()
            posted = (await db.execute(select(LedgerEntry.id).where(LedgerEntry.transaction_id == txn.id).limit(1))).first()
            valid = (payment.operation == "withdraw" and payment.status == "cancel_requested" and
                     payment.blocked_reason == "provider_payouts_not_enabled" and not payment.submission_uncertain and
                     payment.provider_status is None and txn.status == TransactionStatus.processing and not posted and
                     payment.reserved_amount == txn.amount + txn.fee_amount and payment.reserved_amount > 0 and
                     wallet.reserved_balance == holds and wallet.balance >= holds)
            if not valid:
                payment.status, payment.last_error = "review", "withdrawal_cancellation_unsafe"
                await issue(db, payment, payment.last_error)
            else:
                released = payment.reserved_amount
                wallet.reserved_balance -= released
                payment.reserved_amount = Decimal("0")
                payment.status, payment.last_error = "cancelled", None
                txn.status = TransactionStatus.failed
                txn.meta = {**(txn.meta or {}), "cancelled": True, "cancellation_reason": payment.blocked_reason}
                await log_action(db, "WITHDRAWAL_CANCELLED_HOLD_RELEASED", entity_type="payment", entity_id=str(payment.id),
                                 details={"released_amount": str(released), "provider_reference": payment.provider_reference,
                                          "evidence": "explicit_rejection_and_fresh_reference_not_found"})
            self.release(payment, delay=3600)
            await db.commit()

    async def process_one(self, payment_id=None):
        snapshot = await self.claim(payment_id)
        if snapshot is None: return False
        try:
            try:
                data = await self.gateway.verify(snapshot.operation, snapshot.provider_reference)
            except ProviderNotFound:
                if snapshot.status == "cancel_requested":
                    await self.cancel_blocked(snapshot)
                    return True
                if snapshot.status in ("blocked", "cancelled"):
                    async with self.sessions() as db:
                        payment = await self.owned(db, snapshot)
                        if payment:
                            self.release(payment, delay=3600)
                            await db.commit()
                    return True
                # A missing read is not evidence that an uncertain payout failed.
                # Only retry the same provider reference; never release its hold.
                resumable = (snapshot.status == "review" and snapshot.last_error == "account_not_eligible" and
                             snapshot.submission_started_at is None and snapshot.reserved_amount > 0)
                if snapshot.status in ("succeeded", "failed", "reversed", "review") and not resumable:
                    await self.review(snapshot, snapshot.last_error if snapshot.status == "review" and snapshot.last_error else "provider_reference_missing")
                    return True
                if snapshot.operation == "deposit" and snapshot.checkout_url:
                    await self.error(snapshot, "verification_not_available")
                    return True
                if not await self.before_submit(snapshot): return True
                if snapshot.operation == "deposit":
                    url = await self.gateway.initialize(snapshot, snapshot.email)
                    async with self.sessions() as db:
                        payment = await self.owned(db, snapshot)
                        if payment:
                            payment.checkout_url, payment.status, payment.last_error = url, "awaiting_payment", None
                            self.release(payment)
                            await db.commit()
                    return True
                await self.gateway.submit_transfer(snapshot, snapshot.recipient_code)
                # Initiation/HTTP 200 is not a settlement. Verify authoritative
                # status even if the submission response claims success.
                data = await self.gateway.verify(snapshot.operation, snapshot.provider_reference)
            await self.apply(snapshot, data)
        except ProviderPayoutBlocked as exc:
            await self.block(snapshot, str(exc))
        except ProviderError as exc:
            await self.error(snapshot, str(exc))
        except Exception:
            # Keep a retryable intent/hold on unexpected failures. Do not log
            # request objects, credentials, bank details, or raw provider bodies.
            await self.error(snapshot, "processing_error")
        return True

    async def financial_accounts(self, db, user_id):
        accounts = {}
        for kind in (AccountType.user_wallet, AccountType.user_reward, AccountType.user_insurance,
                     AccountType.platform_reward_pool, AccountType.platform_insurance_pool,
                     AccountType.platform_revenue, AccountType.external_gateway, AccountType.platform_payment_expense):
            owner = user_id if kind in (AccountType.user_wallet, AccountType.user_reward, AccountType.user_insurance) else None
            accounts[kind] = await get_or_create_account(db, kind, owner)
        return accounts

    async def provider_fee(self, db, ledger, payment, accounts, amount_minor):
        delta = amount_minor - payment.provider_fee_minor
        if not delta: return
        amount = Decimal(abs(delta)) / 100
        txn = await ledger.start_transaction(type=TransactionType.fee, amount=amount,
            narration="Paystack processing cost adjustment", metadata={"payment_id": str(payment.id)})
        external, expense = accounts[AccountType.external_gateway], accounts[AccountType.platform_payment_expense]
        await ledger.post_entries(txn, [(external, "C" if delta > 0 else "D", amount),
                                       (expense, "D" if delta > 0 else "C", amount)])
        payment.provider_fee_minor = amount_minor

    async def reverse(self, db, ledger, payment, txn, accounts, user):
        amount = Decimal(payment.amount_minor) / 100
        external, wallet = accounts[AccountType.external_gateway], accounts[AccountType.user_wallet]
        expense = accounts[AccountType.platform_payment_expense]
        if payment.operation == "deposit":
            recovered = min(amount, wallet.balance - wallet.reserved_balance)
            shortfall = amount - recovered
            entries = [(external, "C", amount)]
            if recovered: entries.append((wallet, "D", recovered))
            if shortfall:
                entries.append((expense, "D", shortfall))
                user.is_frozen, user.freeze_reason = True, "Deposit reversal requires recovery review"
                await issue(db, payment, "deposit_reversal_shortfall", {"shortfall": str(shortfall)})
        else:
            entries = [(external, "D", amount), (wallet, "C", amount + txn.fee_amount)]
            shortfall = txn.fee_amount
            for kind, allocation in [(AccountType.user_reward, txn.reward_amount),
                                     (AccountType.user_insurance, txn.insurance_contribution),
                                     (AccountType.platform_revenue, txn.fee_amount - txn.reward_amount - txn.insurance_contribution)]:
                recovered = min(allocation, accounts[kind].balance)
                if recovered: entries.append((accounts[kind], "D", recovered))
                shortfall -= recovered
            if shortfall:
                entries.append((expense, "D", shortfall))
                await issue(db, payment, "withdrawal_incentive_reversal_cost", {"cost": str(shortfall)})
        reversal = await ledger.start_transaction(type=TransactionType.reversal, amount=amount,
            initiator_user_id=payment.user_id, narration="Paystack payment reversal",
            metadata={"payment_id": str(payment.id), "original_transaction_id": str(txn.id), "reversal_of": payment.operation})
        await ledger.post_entries(reversal, entries)
        payment.reversal_transaction_id = reversal.id
        txn.status = TransactionStatus.reversed
        payment.status = "reversed"

    async def apply(self, snapshot, data):
        if not isinstance(data, dict):
            await self.review(snapshot, "invalid_provider_snapshot")
            return
        valid = (data.get("reference") == snapshot.provider_reference and type(data.get("amount")) is int and
                 data["amount"] == snapshot.amount_minor and data.get("currency") == snapshot.currency and
                 data.get("domain") == snapshot.mode)
        if snapshot.operation == "withdraw":
            recipient = data.get("recipient") or {}
            valid = valid and isinstance(recipient, dict) and recipient.get("recipient_code") == snapshot.recipient_code
        if not valid:
            await self.review(snapshot, "provider_details_mismatch")
            return
        status = data.get("status")
        if status not in ("success", "failed", "reversed", "pending", "ongoing", "processing", "queued", "otp", "received", "abandoned"):
            await self.review(snapshot, "unknown_provider_status")
            return
        async with self.sessions() as db:
            payment = await self.owned(db, snapshot)
            if payment is None: return
            user = (await db.execute(select(User).where(User.id == payment.user_id).with_for_update(key_share=True)
                                    .execution_options(populate_existing=True))).scalar_one()
            txn = (await db.execute(select(Transaction).where(Transaction.id == payment.transaction_id)
                                   .with_for_update())).scalar_one()
            payment.provider_status, payment.last_error = status, None
            if status in ("success", "failed", "reversed"):
                payment.submission_uncertain = False
            if payment.status == "cancelled" and status not in ("failed", "reversed"):
                user.is_frozen, user.freeze_reason = True, "Provider outcome conflict requires review"
                payment.status, payment.last_error = "review", "terminal_outcome_conflict"
                await issue(db, payment, payment.last_error)
                self.release(payment, delay=3600)
                await db.commit()
                return
            if status in ("pending", "ongoing", "processing", "queued", "otp", "received", "abandoned"):
                if payment.operation == "withdraw" and payment.reserved_amount == 0 and txn.status != TransactionStatus.completed:
                    payment.status, payment.last_error = "review", "withdrawal_reservation_missing"
                    await issue(db, payment, "withdrawal_reservation_missing")
                elif payment.status not in ("succeeded", "reversed", "failed"):
                    payment.status = "awaiting_payment" if payment.operation == "deposit" else "pending"
                if payment.operation == "deposit" and not payment.checkout_url:
                    payment.last_error = "checkout_response_unavailable"
                    await issue(db, payment, "checkout_response_unavailable")
                if status == "otp":
                    payment.last_error = "provider_transfer_approval_required"
                    await issue(db, payment, "provider_transfer_approval_required")
                self.release(payment)
                await db.commit()
                return
            if (status == "success" and payment.operation == "withdraw" and
                    (payment.status in ("failed", "reversed", "cancelled") or
                     (payment.reserved_amount == 0 and txn.status != TransactionStatus.completed))):
                user.is_frozen, user.freeze_reason = True, "Provider outcome conflict requires review"
                await issue(db, payment, "terminal_outcome_conflict")
                payment.status, payment.last_error = "review", "terminal_outcome_conflict"
                self.release(payment, delay=3600)
                await db.commit()
                return
            accounts = await self.financial_accounts(db, payment.user_id)
            ledger = LedgerService(db)
            await ledger.lock_accounts(accounts.values())
            wallet = accounts[AccountType.user_wallet]
            if status == "success" and payment.status not in ("succeeded", "reversed"):
                txn.status, txn.gateway_reference = TransactionStatus.processing, payment.provider_reference
                amount = Decimal(payment.amount_minor) / 100
                if payment.operation == "deposit":
                    entries = [(accounts[AccountType.external_gateway], "D", amount), (wallet, "C", amount)]
                else:
                    if payment.reserved_amount != amount + txn.fee_amount:
                        raise ValueError("Withdrawal reservation missing")
                    wallet.reserved_balance -= payment.reserved_amount
                    payment.reserved_amount = Decimal("0")
                    split = FeeSplit(txn.fee_amount, txn.reward_amount, txn.insurance_contribution,
                                     txn.fee_amount - txn.reward_amount - txn.insurance_contribution)
                    entries = [(wallet, "D", amount + txn.fee_amount), (accounts[AccountType.external_gateway], "C", amount)]
                    entries.extend(await fee_entries(db, payment.user_id, split))
                await ledger.post_entries(txn, entries)
                payment.status = "succeeded"
                await log_action(db, "PAYMENT_VERIFIED_COMPLETED", entity_type="payment", entity_id=str(payment.id))
            elif status in ("failed", "reversed"):
                if payment.status == "succeeded":
                    if status == "reversed":
                        await self.reverse(db, ledger, payment, txn, accounts, user)
                    else:
                        await issue(db, payment, "terminal_outcome_conflict")
                        payment.last_error = "terminal_outcome_conflict"
                        user.is_frozen, user.freeze_reason = True, "Provider outcome conflict requires review"
                elif payment.status not in ("reversed", "cancelled"):
                    if payment.reserved_amount:
                        wallet.reserved_balance -= payment.reserved_amount
                        payment.reserved_amount = Decimal("0")
                    txn.status = TransactionStatus.failed
                    payment.status = "failed" if status == "failed" else "reversed"
                    await log_action(db, "PAYMENT_VERIFIED_RELEASED", entity_type="payment", entity_id=str(payment.id))
            if payment.status in ("succeeded", "reversed"):
                fees = data.get("fees") if payment.operation == "deposit" else data.get("fee_charged")
                if type(fees) is int and fees >= 0:
                    await self.provider_fee(db, ledger, payment, accounts, fees)
                else:
                    await issue(db, payment, "provider_fee_unavailable")
            self.release(payment, delay=3600 if payment.status in ("succeeded", "failed", "reversed", "cancelled") else None)
            await db.commit()
