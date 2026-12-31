import math
from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException, status, Request
from sqlalchemy import select, or_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.database import get_db
from app.core.config import settings
from app.core.limiter import limiter
from app.core.identity import validate_username, CONSENT_VERSION
from app.core.identity_storage import protect_identity, identity_storage_available
from app.core.security import (
    hash_password, verify_password, hash_pin,
    create_access_token, create_refresh_token, hash_refresh_token, decode_token,
)
from app.models.user import User, OTPChannel
from app.models.otp import OTPCode, OTPPurpose
from app.models.token import RefreshToken
from app.models.account import AccountType
from app.schemas.auth import (
    RegisterRequest, VerifyOTPRequest, ResendOTPRequest, LoginRequest,
    TokenResponse, RefreshRequest, SetPinRequest, ChangePinRequest, VerifyPinRequest, UserOut,
)
from app.services.otp_service import OTPService
from app.services.pin_service import authorize_pin, lock_pin_user
from app.services.ledger import get_or_create_account
from app.services.audit import log_action
from app.api.deps import get_current_user, get_client_ip

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get('/registration-options')
async def registration_options():
    email = ((settings.EMAIL_PROVIDER == 'console' and settings.APP_ENV == 'development') or
             (settings.EMAIL_PROVIDER == 'smtp' and bool(settings.SMTP_HOST)) or
             (settings.EMAIL_PROVIDER == 'resend' and bool(settings.RESEND_API_KEY.get_secret_value())))
    sms = ((settings.SMS_PROVIDER == 'console' and settings.APP_ENV == 'development') or
           (settings.SMS_PROVIDER in ('termii','twilio') and bool(settings.SMS_API_KEY)))
    return {'email': email, 'sms': sms, 'identity_submission': identity_storage_available()}


@router.get('/username-available')
@limiter.limit(settings.RATE_LIMIT_LOOKUP)
async def username_available(request: Request, username: str, db: AsyncSession = Depends(get_db)):
    try: value = validate_username(username)
    except ValueError as exc: return {'available': False, 'reason': str(exc)}
    taken = (await db.execute(select(User.id).where(User.username == value))).first()
    return {'available': taken is None, 'reason': 'That username is already taken' if taken else None}


@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_AUTH)
async def register(request: Request, payload: RegisterRequest, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(
        select(User).where(or_(func.lower(User.email) == payload.email, User.phone_number == payload.phone_number,
                              User.username == payload.username))
    )
    if existing.scalars().first():
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with these details already exists")

    number = payload.id_number.get_secret_value()
    try:
        encrypted, fingerprint = protect_identity(payload.id_type, number)
    except ValueError:
        raise HTTPException(503, 'Registration is temporarily unavailable. Please try again later.') from None
    now = datetime.now(timezone.utc)

    user = User(
        full_name=payload.full_name,
        username=payload.username,
        email=payload.email,
        phone_number=payload.phone_number,
        password_hash=hash_password(payload.password),
        preferred_otp_channel=OTPChannel(payload.preferred_otp_channel),
        id_type=payload.id_type, id_number_enc=encrypted, id_number_hash=fingerprint,
        id_number_last4=number[-4:], id_submitted_at=now, kyc_status='submitted',
        identity_consent_at=now, identity_consent_version=CONSENT_VERSION,
    )
    db.add(user)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with these details already exists") from None

    # Provision the user's three ledger accounts up front.
    await get_or_create_account(db, AccountType.user_wallet, user.id)
    await get_or_create_account(db, AccountType.user_reward, user.id)
    await get_or_create_account(db, AccountType.user_insurance, user.id)

    otp_service = OTPService(db)
    channel = OTPChannel(payload.preferred_otp_channel)
    otp = await otp_service.issue(
        purpose=OTPPurpose.registration,
        channel=channel,
        email=payload.email if channel == OTPChannel.email else None,
        phone=payload.phone_number if channel == OTPChannel.sms else None,
        user_id=user.id,
    )

    await log_action(db, "USER_REGISTERED", actor_user_id=str(user.id), actor_role=user.role,
                      entity_type="user", entity_id=str(user.id), ip_address=get_client_ip(request),
                      details={'id_type': payload.id_type, 'kyc_status': 'submitted', 'consent_version': CONSENT_VERSION})
    await db.commit()

    return {"message": "Registration successful. Check your verification code.",
            "user_id": str(user.id), 'username': user.username, 'account_number': user.account_number,
            'kyc_status': user.kyc_status, **_challenge_response(otp)}


def _challenge_response(otp: OTPCode) -> dict:
    now = datetime.now(timezone.utc)
    return {
        "challenge_id": str(otp.id),
        "otp_channel": otp.channel.value,
        "target": otp.target_email if otp.channel == OTPChannel.email else otp.target_phone,
        "expires_at": otp.expires_at.isoformat(),
        "code_length": settings.OTP_LENGTH,
        "resend_available_at": (otp.created_at + timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS)).isoformat(),
        "resend_after_seconds": max(0, math.ceil((
            otp.created_at + timedelta(seconds=settings.OTP_RESEND_COOLDOWN_SECONDS) - now
        ).total_seconds())),
    }


@router.post("/otp/verify")
@limiter.limit(settings.RATE_LIMIT_OTP)
async def verify_otp_endpoint(request: Request, payload: VerifyOTPRequest, db: AsyncSession = Depends(get_db)):
    otp = await OTPService(db).verify(
        purpose=OTPPurpose.registration, code=payload.code, challenge_id=payload.challenge_id
    )
    if otp is None:
        # Persist failed attempts before the dependency rolls back the rejected request.
        await db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired OTP code")

    user = (await db.execute(select(User).where(User.id == otp.user_id))).scalar_one()
    if otp.channel == OTPChannel.email and otp.target_email == user.email:
        user.email_verified = True
    elif otp.channel == OTPChannel.sms and otp.target_phone == user.phone_number:
        user.phone_verified = True
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Verification target no longer matches this account")

    await log_action(db, "OTP_VERIFIED", actor_user_id=str(user.id), entity_type="otp",
                     entity_id=str(otp.id), ip_address=get_client_ip(request),
                     details={"purpose": "registration", "channel": otp.channel.value})
    await db.commit()
    return {"message": "OTP verified successfully", "verified": True}


@router.post("/otp/resend")
@limiter.limit(settings.RATE_LIMIT_OTP)
async def resend_otp(request: Request, payload: ResendOTPRequest, db: AsyncSession = Depends(get_db)):
    previous = (await db.execute(select(OTPCode).where(
        OTPCode.id == payload.challenge_id, OTPCode.purpose == OTPPurpose.registration
    ))).scalar_one_or_none()
    if previous is None or previous.user_id is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid verification challenge")
    user = (await db.execute(select(User).where(User.id == previous.user_id).with_for_update(key_share=True)
                            .execution_options(populate_existing=True))).scalar_one()
    if user.email_verified or user.phone_verified:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Account is already verified")
    # Never let the client substitute the account, target, purpose, or channel.
    otp = await OTPService(db).issue(
        purpose=OTPPurpose.registration, channel=previous.channel, user_id=user.id,
        email=user.email if previous.channel == OTPChannel.email else None,
        phone=user.phone_number if previous.channel == OTPChannel.sms else None,
    )
    await db.commit()
    return {"message": "Verification code resent", **_challenge_response(otp)}


@router.post("/login", response_model=TokenResponse)
@limiter.limit(settings.RATE_LIMIT_AUTH)
async def login(request: Request, payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(or_(func.lower(User.email) == payload.email,
                                                    User.username == payload.email)))
    user = result.scalar_one_or_none()

    generic_error = "Invalid email or password"
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, generic_error)

    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Account is deactivated")
    if user.is_frozen:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Account is frozen: {user.freeze_reason or 'contact support'}")
    if not (user.email_verified or user.phone_verified):
        otp = (await db.execute(select(OTPCode).where(
            OTPCode.user_id == user.id, OTPCode.purpose == OTPPurpose.registration
        ).order_by(OTPCode.created_at.desc()).limit(1))).scalar_one_or_none()
        if otp is None:
            channel = user.preferred_otp_channel
            otp = await OTPService(db).issue(
                purpose=OTPPurpose.registration, channel=channel, user_id=user.id,
                email=user.email if channel == OTPChannel.email else None,
                phone=user.phone_number if channel == OTPChannel.sms else None,
            )
            await db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, {
            "code": "verification_required", "message": "Please verify your account before logging in",
            **_challenge_response(otp),
        })

    access_token = create_access_token(subject=str(user.id), role=user.role.value)
    raw_refresh, refresh_hash, expires_at = create_refresh_token(subject=str(user.id))

    db.add(RefreshToken(
        user_id=user.id,
        token_hash=refresh_hash,
        expires_at=expires_at,
        ip_address=get_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    ))

    user.last_login_at = datetime.now(timezone.utc)
    user.last_login_ip = get_client_ip(request)

    await log_action(db, "LOGIN_SUCCESS", actor_user_id=str(user.id), actor_role=user.role,
                      entity_type="user", entity_id=str(user.id), ip_address=get_client_ip(request))
    await db.commit()

    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        user_id=user.id,
        role=user.role.value,
        pin_set=user.pin_set,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    try:
        decoded = decode_token(payload.refresh_token)
    except Exception:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid refresh token")

    if decoded.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token type")

    token_hash = hash_refresh_token(payload.refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    stored = result.scalar_one_or_none()

    if stored is None or stored.revoked or stored.expires_at.replace(tzinfo=timezone.utc) < datetime.now(timezone.utc):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Refresh token is invalid, expired, or revoked")

    user_result = await db.execute(select(User).where(User.id == stored.user_id))
    user = user_result.scalar_one_or_none()
    if user is None or not user.is_active or user.is_frozen:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Account is not eligible for token refresh")

    # Rotate: revoke old, issue new
    stored.revoked = True
    new_access = create_access_token(subject=str(user.id), role=user.role.value)
    new_raw_refresh, new_hash, new_expires = create_refresh_token(subject=str(user.id))
    new_token_row = RefreshToken(user_id=user.id, token_hash=new_hash, expires_at=new_expires)
    db.add(new_token_row)
    await db.flush()
    stored.replaced_by = new_token_row.id

    await db.commit()

    return TokenResponse(
        access_token=new_access,
        refresh_token=new_raw_refresh,
        user_id=user.id,
        role=user.role.value,
        pin_set=user.pin_set,
    )


@router.post("/logout")
async def logout(payload: RefreshRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    token_hash = hash_refresh_token(payload.refresh_token)
    result = await db.execute(select(RefreshToken).where(RefreshToken.token_hash == token_hash, RefreshToken.user_id == user.id))
    stored = result.scalar_one_or_none()
    if stored:
        stored.revoked = True
    await log_action(db, "LOGOUT", actor_user_id=str(user.id), actor_role=user.role)
    await db.commit()
    return {"message": "Logged out successfully"}


def _check_pin_confirmation(payload: SetPinRequest):
    if payload.pin != payload.confirm_pin:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "PIN and confirmation PIN do not match")


@router.post("/pin/set")
@limiter.limit(settings.RATE_LIMIT_PIN)
async def set_pin(request: Request, payload: SetPinRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _check_pin_confirmation(payload)
    user = await lock_pin_user(db, user.id)
    if user.pin_set or user.pin_hash:
        raise HTTPException(status.HTTP_409_CONFLICT, "A transaction PIN is already set. Use Change PIN.")
    user.pin_hash = hash_pin(payload.pin)
    user.pin_set = True
    user.pin_failed_attempts = 0
    user.pin_locked_until = None
    await log_action(db, "PIN_SET", actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="user", entity_id=str(user.id), ip_address=get_client_ip(request))
    await db.commit()
    return {"message": "Transaction PIN set successfully"}


@router.post("/pin/change")
@limiter.limit(settings.RATE_LIMIT_PIN)
async def change_pin(request: Request, payload: ChangePinRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    _check_pin_confirmation(payload)
    user = await authorize_pin(db, user.id, payload.current_pin, ip_address=get_client_ip(request))
    user.pin_hash = hash_pin(payload.pin)
    await log_action(db, "PIN_CHANGED", actor_user_id=str(user.id), actor_role=user.role,
                     entity_type="user", entity_id=str(user.id), ip_address=get_client_ip(request))
    await db.commit()
    return {"message": "Transaction PIN changed successfully"}


@router.post("/pin/verify")
@limiter.limit(settings.RATE_LIMIT_PIN)
async def verify_pin_endpoint(request: Request, payload: VerifyPinRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    await authorize_pin(db, user.id, payload.pin, ip_address=get_client_ip(request))
    await db.commit()
    return {"message": "PIN verified", "valid": True}


@router.get("/me", response_model=UserOut)
async def get_me(user: User = Depends(get_current_user)):
    return user
