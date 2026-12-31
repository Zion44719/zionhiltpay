"""python -m scripts.payment_worker [--once | --reconcile-only] [--from ... --to ...]"""
import argparse
import asyncio
from datetime import datetime, timedelta
import logging

from sqlalchemy import select, or_, func

from app.core.config import settings
from app.core.database import AsyncSessionLocal, engine
from app.models.payment import ReconciliationRun
from app.services.payment_worker import PaymentWorker, utcnow
from app.services.reconciliation import SettlementReconciler
from app.services.live_payments import validate_live_database


async def run(args):
    settings.validate_payments()
    if settings.PAYMENT_PROVIDER != "paystack":
        raise ValueError("Set PAYMENT_PROVIDER=paystack before starting this worker")
    async with AsyncSessionLocal() as db:
        await validate_live_database(db)
    worker = PaymentWorker(AsyncSessionLocal)
    reconciler = SettlementReconciler(AsyncSessionLocal)
    if args.reconcile_only:
        await reconciler.run(datetime.fromisoformat(args.start) if args.start else None,
                             datetime.fromisoformat(args.end) if args.end else None)
        return
    while True:
        for _ in range(50):
            if not await worker.process_one(): break
        async with AsyncSessionLocal() as db:
            requested = (await db.execute(select(ReconciliationRun.id).where(
                ReconciliationRun.mode == settings.PAYSTACK_MODE,
                or_(ReconciliationRun.status == "queued", (ReconciliationRun.status == "running") &
                    (ReconciliationRun.lease_until <= utcnow()))
            ).order_by(ReconciliationRun.created_at).limit(1))).scalar_one_or_none()
            last = (await db.execute(select(func.max(ReconciliationRun.created_at)).where(
                ReconciliationRun.mode == settings.PAYSTACK_MODE
            ))).scalar_one()
        try:
            if requested:
                await reconciler.run(run_id=requested)
            elif last is None or last < utcnow() - timedelta(seconds=settings.PAYMENT_RECONCILIATION_SECONDS):
                await reconciler.run()
        except Exception:
            logging.getLogger("zionhiltpay.worker").warning("Reconciliation incomplete; inspect durable reconciliation runs")
        if args.once: return
        await asyncio.sleep(2)


async def main(args):
    try:
        await run(args)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--reconcile-only", action="store_true")
    parser.add_argument("--from", dest="start")
    parser.add_argument("--to", dest="end")
    args = parser.parse_args()
    asyncio.run(main(args))
