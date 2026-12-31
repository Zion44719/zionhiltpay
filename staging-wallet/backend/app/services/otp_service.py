"""
OTP service — generation, channel-based delivery (email/SMS), and verification.

Delivery providers are pluggable:
  EMAIL_PROVIDER=console -> prints to server logs (default/dev, no setup needed)
  EMAIL_PROVIDER=smtp    -> sends real email via SMTP creds in .env
  EMAIL_PROVIDER=resend  -> sends email over HTTPS (works on Render Free)
  SMS_PROVIDER=console   -> prints to server logs (default/dev, no setup needed)
  SMS_PROVIDER=termii    -> sends real SMS via Termii (good NG number coverage)
  SMS_PROVIDER=twilio    -> sends real SMS via Twilio

Real delivery failures abort issuance. Console delivery is development-only;
production never falls back to logging verification codes.
"""
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.security import generate_otp_code, hash_otp, verify_otp
from app.models.otp import OTPCode, OTPPurpose
from app.models.user import OTPChannel, User

logger = logging.getLogger("zionhiltpay.otp")


def _otp_email_body(code: str, purpose: str) -> tuple[str, str]:
    subject = f"Your ZionhiltPay verification code: {code}"
    body = (
        f"Your ZionhiltPay verification code is: {code}\n\n"
        f"This code expires in {settings.OTP_EXPIRE_MINUTES} minutes and is for: {purpose}.\n"
        f"If you didn't request this, you can safely ignore this email."
    )
    return subject, body


async def _send_smtp_email(to_email: str, subject: str, body: str) -> None:
    """Real SMTP send via aiosmtplib, using creds from settings."""
    import aiosmtplib
    from email.message import EmailMessage

    msg = EmailMessage()
    msg["From"] = settings.EMAIL_FROM
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content(body)

    await aiosmtplib.send(
        msg,
        hostname=settings.SMTP_HOST,
        port=settings.SMTP_PORT,
        username=settings.SMTP_USER or None,
        password=settings.SMTP_PASSWORD or None,
        start_tls=True,
    )


async def _deliver_email(to_email: str, code: str, purpose: str) -> None:
    subject, body = _otp_email_body(code, purpose)
    if settings.EMAIL_PROVIDER == "resend":
        key = settings.RESEND_API_KEY.get_secret_value()
        if not key or not settings.EMAIL_FROM or settings.EMAIL_FROM.endswith(".local"):
            raise RuntimeError("Resend delivery is not configured")
        # No redirects or implicit retries: an uncertain send must fail issuance,
        # never fall back to logs or leave a usable uncommitted challenge.
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
                response = await client.post("https://api.resend.com/emails",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"from": settings.EMAIL_FROM, "to": [to_email],
                          "subject": subject, "text": body})
            if response.status_code != 200:
                raise ValueError("Email send rejected")
            result = response.json()
            if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not result["id"]:
                raise ValueError("Invalid email acknowledgment")
        except (httpx.HTTPError, ValueError):
            # Provider bodies and HTTP errors may contain recipients, codes or keys.
            raise RuntimeError("Email delivery failed") from None
        return
    if settings.EMAIL_PROVIDER == "smtp":
        if not settings.SMTP_HOST:
            raise RuntimeError("SMTP delivery is not configured")
        await _send_smtp_email(to_email, subject, body)
        return
    if settings.EMAIL_PROVIDER != "console" or settings.APP_ENV != "development":
        raise RuntimeError("A real email provider is required")
    logger.info("[EMAIL OTP] To: %s | Purpose: %s | Code: %s (expires in %s min)",
                to_email, purpose, code, settings.OTP_EXPIRE_MINUTES)


async def _send_termii_sms(to_phone: str, message: str) -> None:
    """Real SMS send via Termii (https://termii.com) — strong Nigerian number coverage."""
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            "https://api.ng.termii.com/api/sms/send",
            json={
                "to": to_phone,
                "from": settings.SMS_SENDER_ID,
                "sms": message,
                "type": "plain",
                "channel": "generic",
                "api_key": settings.SMS_API_KEY,
            },
        )
        resp.raise_for_status()
        data = resp.json()
        if str(data.get("code")) not in ("ok", "200"):
            raise RuntimeError(f"Termii rejected the send: {data}")


async def _send_twilio_sms(to_phone: str, message: str) -> None:
    """Real SMS send via Twilio. Expects SMS_API_KEY formatted as 'ACCOUNT_SID:AUTH_TOKEN:FROM_NUMBER'."""
    try:
        account_sid, auth_token, from_number = settings.SMS_API_KEY.split(":")
    except ValueError:
        raise RuntimeError(
            "For SMS_PROVIDER=twilio, SMS_API_KEY must be 'ACCOUNT_SID:AUTH_TOKEN:FROM_NUMBER'"
        )
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.post(
            f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json",
            data={"To": to_phone, "From": from_number, "Body": message},
            auth=(account_sid, auth_token),
        )
        resp.raise_for_status()


async def _deliver_sms(to_phone: str, code: str, purpose: str) -> None:
    message = f"Your ZionhiltPay verification code is {code}. Expires in {settings.OTP_EXPIRE_MINUTES} min. Do not share this code."

    if settings.SMS_PROVIDER in ("termii", "twilio"):
        if not settings.SMS_API_KEY:
            raise RuntimeError("SMS delivery is not configured")
        if settings.SMS_PROVIDER == "termii":
            await _send_termii_sms(to_phone, message)
        else:
            await _send_twilio_sms(to_phone, message)
        return
    if settings.SMS_PROVIDER != "console" or settings.APP_ENV != "development":
        raise RuntimeError("A real SMS provider is required")
    logger.info("[SMS OTP] To: %s | Purpose: %s | Code: %s (expires in %s min)",
                to_phone, purpose, code, settings.OTP_EXPIRE_MINUTES)


class OTPService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def issue(
        self,
        purpose: OTPPurpose,
        channel: OTPChannel,
        email: Optional[str] = None,
        phone: Optional[str] = None,
        user_id=None,
    ) -> OTPCode:
        if user_id is None:
            raise ValueError("OTP challenges must belong to a user")
        # Lock the owner first, consistently with verification/resend. This
        # serializes challenge issuance even when no challenge row exists yet.
        await self.db.execute(select(User).where(User.id == user_id).with_for_update(key_share=True))
        result = await self.db.execute(
            select(OTPCode).where(OTPCode.user_id == user_id, OTPCode.purpose == purpose)
            .order_by(OTPCode.created_at.desc()).limit(1)
        )
        previous = result.scalar_one_or_none()
        if previous:
            retry_after = math.ceil((previous.created_at + timedelta(
                seconds=settings.OTP_RESEND_COOLDOWN_SECONDS
            ) - datetime.now(timezone.utc)).total_seconds())
            if retry_after > 0:
                raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                                    "Please wait before requesting another code",
                                    headers={"Retry-After": str(retry_after)})
        active = await self.db.execute(select(OTPCode).where(
            OTPCode.user_id == user_id, OTPCode.purpose == purpose, OTPCode.consumed.is_(False)
        ))
        for old in active.scalars():
            old.consumed = True

        code = generate_otp_code(settings.OTP_LENGTH)
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.OTP_EXPIRE_MINUTES)

        otp = OTPCode(
            user_id=user_id,
            target_email=email,
            target_phone=phone,
            channel=channel,
            purpose=purpose,
            code_hash=hash_otp(code),
            max_attempts=settings.OTP_MAX_ATTEMPTS,
            expires_at=expires_at,
        )
        self.db.add(otp)
        await self.db.flush()

        try:
            if channel == OTPChannel.email and email and not phone:
                await _deliver_email(email, code, purpose.value)
            elif channel == OTPChannel.sms and phone and not email:
                await _deliver_sms(phone, code, purpose.value)
            else:
                raise ValueError("No valid delivery target for chosen OTP channel")
        except Exception:
            # Do not include provider errors: they can contain credentials or codes.
            logger.warning("OTP delivery failed (channel=%s)", channel.value)
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                                "Unable to send a verification code. Please try again.") from None

        return otp

    async def verify(
        self,
        purpose: OTPPurpose,
        code: str,
        challenge_id,
    ) -> Optional[OTPCode]:
        owner_id = (await self.db.execute(select(OTPCode.user_id).where(
            OTPCode.id == challenge_id, OTPCode.purpose == purpose
        ))).scalar_one_or_none()
        if owner_id is None:
            return None
        await self.db.execute(select(User).where(User.id == owner_id).with_for_update(key_share=True))
        result = await self.db.execute(
            select(OTPCode).where(OTPCode.id == challenge_id, OTPCode.purpose == purpose)
            .with_for_update().execution_options(populate_existing=True)
        )
        otp = result.scalar_one_or_none()

        if otp is None or otp.consumed or otp.expires_at <= datetime.now(timezone.utc):
            return None
        if otp.attempts >= otp.max_attempts:
            return None

        otp.attempts += 1
        if not verify_otp(code, otp.code_hash):
            await self.db.flush()
            return None

        otp.consumed = True
        await self.db.flush()
        return otp
