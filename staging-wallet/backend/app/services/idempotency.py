"""Database-local request deduplication. Keys/results commit with ledger writes.

This cannot resolve an external payout accepted immediately before a process
crash. A real provider adapter needs its own durable payment lifecycle and key.
"""
from typing import Annotated
import hashlib
import json

from fastapi import Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.models.idempotency import IdempotencyRecord
from app.schemas.wallet import TransactionOut

IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=16, max_length=128,
                                    pattern=r"^[A-Za-z0-9._:-]+$")]


def request_hash(payload) -> str:
    # PINs are authorization, not payment intent. Never store them or their hash.
    data = payload.model_dump(mode="json", exclude={"pin", "quote_token"})
    # Preserve fingerprints for pre-Paystack bank-detail requests during an
    # upgrade. An absent new optional field must not invalidate an old retry.
    if data.get("beneficiary_id") is None:
        data.pop("beneficiary_id", None)
    data["amount"] = format(payload.amount, ".2f")
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def replay(record, operation, fingerprint):
    if record.operation != operation or record.request_hash != fingerprint:
        raise HTTPException(409, "Idempotency-Key was already used for different payment details")
    if record.status_code is None:
        raise HTTPException(409, "This payment is still processing", headers={"Retry-After": "1"})
    return JSONResponse(record.response_body, status_code=record.status_code,
                        headers={"Idempotency-Replayed": "true"})


async def replay_existing(db, user_id, key, operation, fingerprint):
    record = (await db.execute(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user_id, IdempotencyRecord.key == key
    ).execution_options(populate_existing=True))).scalar_one_or_none()
    return replay(record, operation, fingerprint) if record else None


async def begin_request(db, user_id, key, operation, fingerprint):
    # A competing insert waits for the original commit/rollback. The unique
    # constraint works across workers and survives application restarts.
    record_id = (await db.execute(insert(IdempotencyRecord).values(
        user_id=user_id, key=key, operation=operation, request_hash=fingerprint,
    ).on_conflict_do_nothing(index_elements=["user_id", "key"])
        .returning(IdempotencyRecord.id))).scalar_one_or_none()
    if record_id is None:
        return None, await replay_existing(db, user_id, key, operation, fingerprint)
    return await db.get(IdempotencyRecord, record_id), None


async def finish_request(db, record, *, transaction=None, detail=None, status_code=201, response_body=None):
    # Serialize before committing: response failures must not lose the key.
    body = response_body if response_body is not None else ({"detail": detail} if detail is not None else
            TransactionOut.model_validate(transaction).model_dump(mode="json"))
    record.transaction_id = transaction.id if transaction is not None else None
    record.response_body = body
    record.status_code = status_code
    await db.commit()
    return JSONResponse(body, status_code=status_code)
