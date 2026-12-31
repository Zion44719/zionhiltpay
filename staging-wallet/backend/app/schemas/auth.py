import re
import uuid
from typing import Annotated, Literal
from pydantic import BaseModel, EmailStr, Field, field_validator, ConfigDict, SecretStr, StrictBool, ValidationInfo
from app.core.identity import validate_username, normalize_phone, normalize_id_number

Pin = Annotated[str, Field(pattern=r"^[0-9]{4,6}$")]


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', hide_input_in_errors=True)
    full_name: str = Field(min_length=2, max_length=150)
    username: str = Field(max_length=20)
    email: EmailStr
    phone_number: str
    password: str
    preferred_otp_channel: str = "email"  # 'email' or 'sms'
    id_type: Literal['national_id', 'drivers_license']
    id_number: SecretStr
    consent_id_processing: StrictBool

    @field_validator('full_name')
    @classmethod
    def clean_name(cls, value):
        value = ' '.join(value.split())
        if len(value) < 2: raise ValueError('Please enter your full name')
        return value

    @field_validator('username')
    @classmethod
    def clean_username(cls, value): return validate_username(value)

    @field_validator('email')
    @classmethod
    def clean_email(cls, value): return str(value).lower()

    @field_validator('id_number', mode='before')
    @classmethod
    def clean_id(cls, value, info: ValidationInfo):
        if not isinstance(value, str) or len(value) > 64: raise ValueError('Enter a valid ID number')
        return normalize_id_number(info.data.get('id_type', ''), value)

    @field_validator('consent_id_processing')
    @classmethod
    def require_consent(cls, value):
        if value is not True: raise ValueError('Consent to identity processing is required')
        return value

    @field_validator("phone_number")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_phone(v)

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
    # Retain the existing wire field for email clients; also accept a username.
    email: str = Field(min_length=3, max_length=255)
    password: str

    @field_validator('email')
    @classmethod
    def normalize_identifier(cls, value): return value.strip().lower()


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
    username: str | None = None
    account_number: str
    id_type: str | None = None
    id_number_last4: str | None = None
    kyc_status: str
    email: str
    phone_number: str
    role: str
    email_verified: bool
    phone_verified: bool
    pin_set: bool
    kyc_level: int
    is_active: bool
    is_frozen: bool
