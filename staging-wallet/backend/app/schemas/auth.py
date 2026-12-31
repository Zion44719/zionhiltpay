import re
import uuid
from typing import Annotated, Literal
from pydantic import BaseModel, EmailStr, Field, field_validator, ConfigDict

Pin = Annotated[str, Field(pattern=r"^[0-9]{4,6}$")]


class RegisterRequest(BaseModel):
    full_name: str
    email: EmailStr
    phone_number: str
    password: str
    preferred_otp_channel: str = "email"  # 'email' or 'sms'

    @field_validator("phone_number")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"^\+?[0-9]{10,15}$", v):
            raise ValueError("Phone number must be 10-15 digits, optionally starting with '+'")
        return v

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not re.search(r"[A-Z]", v):
            raise ValueError("Password must contain at least one uppercase letter")
        if not re.search(r"[a-z]", v):
            raise ValueError("Password must contain at least one lowercase letter")
        if not re.search(r"[0-9]", v):
            raise ValueError("Password must contain at least one digit")
        return v

    @field_validator("preferred_otp_channel")
    @classmethod
    def validate_channel(cls, v: str) -> str:
        if v not in ("email", "sms"):
            raise ValueError("preferred_otp_channel must be 'email' or 'sms'")
        return v


class VerifyOTPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: uuid.UUID
    purpose: Literal["registration"] = "registration"
    code: str = Field(pattern=r"^[0-9]{4,10}$")


class ResendOTPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    challenge_id: uuid.UUID


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: uuid.UUID
    role: str
    pin_set: bool


class RefreshRequest(BaseModel):
    refresh_token: str


class SetPinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pin: Pin
    confirm_pin: Pin

    @field_validator("pin")
    @classmethod
    def validate_pin(cls, v: str) -> str:
        if len(set(v)) == 1 or v in ("1234", "12345", "123456", "4321", "54321", "654321"):
            raise ValueError("Choose a less predictable transaction PIN")
        return v


class ChangePinRequest(SetPinRequest):
    current_pin: Pin


class VerifyPinRequest(BaseModel):
    pin: Pin


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    full_name: str
    email: str
    phone_number: str
    role: str
    email_verified: bool
    phone_verified: bool
    pin_set: bool
    kyc_level: int
    is_active: bool
    is_frozen: bool
