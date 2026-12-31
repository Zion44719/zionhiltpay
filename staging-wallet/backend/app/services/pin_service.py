"""PIN authorization shared by all sensitive routes.

Call before any business writes. Failed attempts commit only the authorization
counter/audit record before raising, so the request rollback cannot erase them.
The user row lock serializes attempts, setup, changes, and authorized payments.
"""
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import verify_pin
from app.models.user import User
from app.services.audit import log_action


async def lock_pin_user(db: AsyncSession, user_id) -> User:
    result = await db.execute(
        # FOR NO KEY UPDATE serializes PIN state while allowing other users'
        # transactions to reference this user through foreign keys.
        select(User).where(User.id == user_id).with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    user = result.scalar_one_or_none()
    if user is None or not user.is_active or user.is_frozen:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account cannot authorize this action")
    if not (user.email_verified or user.phone_verified):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Verify your account first")
    return user


async def authorize_pin(db: AsyncSession, user_id, pin: str, *, ip_address=None) -> User:
    user = await lock_pin_user(db, user_id)
    if not user.pin_set or not user.pin_hash:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Please set a transaction PIN first")

    now = datetime.now(timezone.utc)
    if user.pin_locked_until:
        if user.pin_locked_until > now:
            raise HTTPException(status.HTTP_423_LOCKED, "Transaction PIN is locked. Try again after the cooldown.")
        user.pin_failed_attempts = 0
        user.pin_locked_until = None

    if not verify_pin(pin, user.pin_hash):
        user.pin_failed_attempts += 1
        locked = user.pin_failed_attempts >= settings.PIN_MAX_FAILED_ATTEMPTS
        if locked:
            user.pin_locked_until = now + timedelta(minutes=settings.PIN_LOCK_MINUTES)
        await log_action(
            db, "PIN_LOCKED" if locked else "PIN_FAILED", actor_user_id=str(user.id),
            actor_role=user.role, ip_address=ip_address,
            details={"failed_attempts": user.pin_failed_attempts},
        )
        await db.commit()
        raise HTTPException(
            status.HTTP_423_LOCKED if locked else status.HTTP_400_BAD_REQUEST,
            "Transaction PIN is locked. Try again after the cooldown." if locked else "Incorrect transaction PIN",
        )

    user.pin_failed_attempts = 0
    user.pin_locked_until = None
    await db.flush()
    return user
