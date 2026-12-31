from datetime import timedelta
from decimal import Decimal
import uuid

from sqlalchemy import select, func
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.models.account import AccountType, Account
from app.models.payment import PaymentIntent, SettlementReport, ReconciliationRun
from app.services.ledger import LedgerService, get_or_create_account
from app.models.transaction import TransactionType, LedgerEntry
from app.services.payment_worker import PaymentWorker, issue, utcnow
from app.services.paystack import paystack, ProviderError
from app.services.live_payments import ledger_discrepancies, reservation_discrepancies


class SettlementReconciler:
    def __init__(self, sessions, gateway=None):
        self.sessions = sessions
        self.gateway = gateway or paystack
        self.worker = PaymentWorker(sessions, self.gateway)

    async def run(self, start=None, end=None, run_id=None):
        async with self.sessions() as db:
            end = end or utcnow()
            if start is None:
                last = (await db.execute(select(func.max(ReconciliationRun.end_at)).where(
                    ReconciliationRun.mode == settings.PAYSTACK_MODE, ReconciliationRun.status == "completed"
                ))).scalar_one()
                first = (await db.execute(select(func.min(PaymentIntent.created_at)).where(
                    PaymentIntent.mode == settings.PAYSTACK_MODE
                ))).scalar_one()
                start = last - timedelta(days=3) if last else (first - timedelta(days=1) if first else end - timedelta(days=7))
            if start.tzinfo is None or end.tzinfo is None or start >= end:
                raise ValueError("A valid UTC-aware reconciliation interval is required")
            if run_id:
                run = (await db.execute(select(ReconciliationRun).where(ReconciliationRun.id == run_id)
                                       .with_for_update())).scalar_one()
                if run.mode != settings.PAYSTACK_MODE or run.status not in ("queued", "running"):
                    return None
                if run.lease_until and run.lease_until > utcnow(): return None
                start, end = run.start_at, run.end_at
            else:
                run = ReconciliationRun(mode=settings.PAYSTACK_MODE, start_at=start, end_at=end)
                db.add(run)
            token = uuid.uuid4()
            run.status, run.lease_token, run.lease_until = "running", token, utcnow() + timedelta(minutes=15)
            await db.flush()
            run_id = run.id
            await db.commit()
        try:
            observed_at = utcnow()
            headers = await self.gateway.settlements(start, end)
            for header in headers:
                items = await self.gateway.settlement_items(header["id"])
                await self.report(header, items, observed_at=observed_at)
            async with self.sessions() as db:
                drift = await ledger_discrepancies(db)
                reservations = await reservation_discrepancies(db)
                for account_id in drift:
                    await issue(db, None, f"account_ledger_drift:{account_id}")
                for account_id in reservations:
                    await issue(db, None, f"reservation_drift:{account_id}")
                await db.commit()
                if drift or reservations: raise ProviderError("local_ledger_drift")
            async with self.sessions() as db:
                run = await db.get(ReconciliationRun, run_id)
                if run.lease_token != token: return run_id
                run.status, run.report_count = "completed", len(headers)
                run.lease_token, run.lease_until = None, None
                await db.commit()
        except Exception:
            async with self.sessions() as db:
                run = await db.get(ReconciliationRun, run_id)
                if run.lease_token == token:
                    run.status, run.last_error = "failed", "settlement_fetch_or_processing_failed"
                    run.lease_token, run.lease_until = None, None
                    await db.commit()
            raise ProviderError("reconciliation_incomplete") from None
        return run_id

    async def report(self, header, items, *, observed_at=None):
        fetched_at = observed_at or utcnow()
        if header.get("domain") != settings.PAYSTACK_MODE or header.get("currency") != "NGN":
            raise ProviderError("settlement_mode_or_currency_mismatch")
        for field in ("total_processed", "total_fees", "effective_amount"):
            if type(header.get(field)) is not int or header[field] < 0:
                raise ProviderError("invalid_settlement_totals")
        discrepancies, seen, matched = [], set(), 0
        gross, fees = 0, 0
        for item in items:
            reference = item.get("reference")
            if (not isinstance(reference, str) or reference in seen or type(item.get("amount")) is not int or
                    type(item.get("fees")) is not int or item["amount"] <= 0 or item["fees"] < 0):
                discrepancies.append({"code": "invalid_or_duplicate_item"})
                continue
            seen.add(reference)
            gross += item["amount"]
            fees += item["fees"]
            async with self.sessions() as db:
                payment = (await db.execute(select(PaymentIntent).where(
                    PaymentIntent.mode == settings.PAYSTACK_MODE, PaymentIntent.provider_reference == reference
                ))).scalar_one_or_none()
                payment_id = payment.id if payment else None
            if payment_id is None:
                discrepancies.append({"code": "unknown_payment", "reference": reference[:80]})
                continue
            # Reconcile missing callbacks through the same verify/post path.
            await self.worker.process_one(payment_id)
            async with self.sessions() as db:
                payment = await db.get(PaymentIntent, payment_id)
                credited = (await db.execute(select(func.coalesce(func.sum(LedgerEntry.amount), 0))
                    .join(Account, Account.id == LedgerEntry.account_id).where(
                        LedgerEntry.transaction_id == payment.transaction_id, LedgerEntry.direction == "C",
                        Account.user_id == payment.user_id, Account.account_type == AccountType.user_wallet
                    ))).scalar_one()
                valid = (payment.operation == "deposit" and item.get("domain") == payment.mode and
                         item.get("currency") == payment.currency and item.get("status") == "success" and
                         payment.amount_minor == item["amount"] and payment.provider_fee_minor == item["fees"] and
                         payment.status in ("succeeded", "reversed") and credited == Decimal(payment.amount_minor) / 100)
                if valid: matched += 1
                else: discrepancies.append({"code": "local_provider_mismatch", "payment_id": str(payment_id)})
        if (gross != header["total_processed"] or fees != header["total_fees"] or
                gross - fees != header["effective_amount"] or header.get("deductions") not in (None, [], {}, 0)):
            discrepancies.append({"code": "settlement_totals_or_deductions_mismatch"})
        status = "pending" if header.get("status") == "pending" else (
            "matched" if header.get("status") == "success" and not discrepancies else "needs_review")
        async with self.sessions() as db:
            inserted = (await db.execute(insert(SettlementReport).values(
                mode=settings.PAYSTACK_MODE, provider_id=str(header["id"]), status=status, currency="NGN",
                gross_minor=gross, fees_minor=fees, net_minor=header["effective_amount"],
                matched_count=matched, item_count=len(items), discrepancies=discrepancies,
            ).on_conflict_do_nothing(index_elements=["mode", "provider_id"]).returning(SettlementReport.id))).scalar_one_or_none()
            report = (await db.execute(select(SettlementReport).where(
                SettlementReport.mode == settings.PAYSTACK_MODE, SettlementReport.provider_id == str(header["id"])
            ).with_for_update())).scalar_one()
            if inserted is None and report.checked_at > fetched_at:
                await db.rollback()
                return
            if report.bank_transaction_id and report.net_minor != header["effective_amount"]:
                report.status = "needs_review"
                report.discrepancies = [{"code": "settlement_changed_after_receipt"}]
                report.checked_at = fetched_at
                await issue(db, None, f"settlement_changed_after_receipt:{report.id}",
                            {"recorded_net": report.net_minor, "reported_net": header["effective_amount"]})
                await db.commit()
                return
            report.status, report.discrepancies = status, discrepancies
            report.gross_minor, report.fees_minor, report.net_minor = gross, fees, header["effective_amount"]
            report.matched_count, report.item_count, report.checked_at = matched, len(items), fetched_at
            if discrepancies:
                await issue(db, None, f"settlement_discrepancy:{report.id}", {"report_id": str(report.id)})
            await db.commit()


async def confirm_bank_receipt(db, report, amount_minor, bank_reference, admin_id):
    """Manual bank-statement evidence, distinct from provider payout reports."""
    if report.bank_transaction_id:
        if report.bank_reference != bank_reference or report.net_minor != amount_minor:
            raise ValueError("A different bank receipt is already recorded")
        return report.bank_transaction_id
    if report.status != "matched" or report.net_minor != amount_minor or amount_minor <= 0:
        raise ValueError("A fully matched settlement and its exact net receipt are required")
    if await ledger_discrepancies(db) or await reservation_discrepancies(db):
        raise ValueError("Resolve ledger discrepancies before recording a bank receipt")
    bank = await get_or_create_account(db, AccountType.bank_settlement)
    external = await get_or_create_account(db, AccountType.external_gateway)
    ledger = LedgerService(db)
    amount = Decimal(amount_minor) / 100
    txn = await ledger.start_transaction(type=TransactionType.transfer, amount=amount,
        narration="Verified bank settlement receipt", metadata={"settlement_report_id": str(report.id), "confirmed_by": str(admin_id)})
    await ledger.post_entries(txn, [(external, "C", amount), (bank, "D", amount)])
    report.bank_reference, report.bank_transaction_id = bank_reference, txn.id
    return txn.id
