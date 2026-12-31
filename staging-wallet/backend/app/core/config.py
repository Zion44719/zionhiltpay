"""
ZionhiltPay — application configuration.
All secrets/config are loaded from environment variables (.env in dev,
real secret manager in production). Nothing sensitive is hardcoded.
"""
from functools import lru_cache
from typing import List, Literal
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr, field_validator, model_validator
from sqlalchemy.engine import make_url
from urllib.parse import urlsplit
import certifi


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    # --- App ---
    APP_NAME: str = "ZionhiltPay"
    APP_ENV: str = "development"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True
    PUBLIC_ORIGIN: str = ""
    AUTO_CREATE_SCHEMA: bool = True
    PAYMENT_WORKER_IN_PROCESS: bool = False

    # --- Database ---
    DATABASE_URL: str = "postgresql+asyncpg://zionhilt:zionhilt@db:5432/zionhiltpay"
    SYNC_DATABASE_URL: str = "postgresql+psycopg2://zionhilt:zionhilt@db:5432/zionhiltpay"

    @field_validator("DATABASE_URL", "SYNC_DATABASE_URL", mode="before")
    @classmethod
    def database_driver(cls, value, info):
        if isinstance(value, str) and value.startswith(("postgres://", "postgresql://", "postgresql+")):
            if value.startswith("postgres://"): value = "postgresql://" + value[len("postgres://"):]
            url = make_url(value)
            if url.host and url.host.endswith(".neon.tech"):
                if info.field_name == "SYNC_DATABASE_URL" and "-pooler" in url.host.split(".")[0]:
                    raise ValueError("Use a direct Neon endpoint for deployment migrations and session advisory locks")
                driver = "postgresql+psycopg" if info.field_name == "DATABASE_URL" else "postgresql+psycopg2"
                query = dict(url.query)
                if query.get("sslmode", "require") not in ("require", "verify-ca", "verify-full"):
                    raise ValueError("Neon connections require TLS")
                query.update(sslmode="verify-full", channel_binding="require")
                query.setdefault("sslrootcert", certifi.where())
                return url.set(drivername=driver, query=query).render_as_string(hide_password=False)
            driver = "postgresql+asyncpg" if info.field_name == "DATABASE_URL" else "postgresql+psycopg2"
            # Preserve explicit non-Neon driver choices used by local tooling.
            if "+" not in url.drivername:
                return url.set(drivername=driver).render_as_string(hide_password=False)
        return value

    @model_validator(mode="after")
    def public_origin_urls(self):
        if self.PUBLIC_ORIGIN:
            origin = urlsplit(self.PUBLIC_ORIGIN)
            if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password or
                    origin.path not in ("", "/") or origin.query or origin.fragment):
                raise ValueError("PUBLIC_ORIGIN must be an HTTPS origin")
            self.PUBLIC_ORIGIN = self.PUBLIC_ORIGIN.rstrip("/")
            self.CORS_ORIGINS = [self.PUBLIC_ORIGIN]
            self.PAYSTACK_CALLBACK_URL = self.PUBLIC_ORIGIN + "/deposit"
        return self

    # --- Security / JWT ---
    JWT_SECRET_KEY: str = "CHANGE_ME_IN_PRODUCTION_super_secret_key_min_32_chars"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    PIN_MAX_FAILED_ATTEMPTS: int = 3
    PIN_LOCK_MINUTES: int = 30
    DATA_ENCRYPTION_KEY: SecretStr = SecretStr("")
    IDENTITY_FINGERPRINT_KEY: SecretStr = SecretStr("")

    # --- OTP ---
    OTP_LENGTH: int = Field(default=6, ge=4, le=10)
    OTP_EXPIRE_MINUTES: int = 10
    OTP_MAX_ATTEMPTS: int = 5
    OTP_RESEND_COOLDOWN_SECONDS: int = 60

    # --- Email (console is development-only) ---
    EMAIL_PROVIDER: str = "console"  # console | smtp | resend | disabled
    RESEND_API_KEY: SecretStr = SecretStr("")
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    EMAIL_FROM: str = "no-reply@zionhiltpay.local"

    # --- SMS (mock/console by default; swap for Termii/Twilio in production) ---
    SMS_PROVIDER: str = "console"  # console | termii | twilio
    SMS_API_KEY: str = ""
    SMS_SENDER_ID: str = "ZionhiltPay"

    # --- CORS ---
    CORS_ORIGINS: List[str] = ["http://localhost:5173", "http://localhost:3000"]

    # --- Rate limiting ---
    RATE_LIMIT_DEFAULT: str = "100/minute"
    RATE_LIMIT_AUTH: str = "10/minute"
    RATE_LIMIT_LOOKUP: str = "20/minute"
    RATE_LIMIT_OTP: str = "5/minute"
    RATE_LIMIT_PIN: str = "10/minute"

    # --- Business rules (fallback defaults; live values in platform_config table) ---
    REWARD_RATE: float = 0.0050
    INSURANCE_CONTRIBUTION_RATE: float = 0.0100
    TRANSACTION_FEE_RATE: float = 0.0150
    WITHDRAWAL_FEE_FLAT: float = 25.00

    # --- Mock payment gateway ---
    MOCK_GATEWAY_SUCCESS_RATE: float = 0.95
    MOCK_GATEWAY_LATENCY_MS: int = 400

    PAYMENT_PROVIDER: Literal["mock", "paystack"] = "mock"
    PAYSTACK_MODE: Literal["test", "live"] = "test"
    PAYSTACK_SECRET_KEY: SecretStr = SecretStr("")
    PAYSTACK_WEBHOOK_SECRET: SecretStr = SecretStr("")
    PAYSTACK_CALLBACK_URL: str = "http://localhost:5173/deposit"
    PAYMENT_HTTP_TIMEOUT_SECONDS: int = Field(default=15, ge=1, le=60)
    PAYMENT_LEASE_SECONDS: int = Field(default=120, ge=90)
    PAYMENT_POLL_SECONDS: int = Field(default=60, ge=1)
    PAYMENT_RECONCILIATION_SECONDS: int = Field(default=3600, ge=60)

    def validate_payments(self):
        if self.PAYMENT_WORKER_IN_PROCESS and self.APP_ENV != "staging":
            raise ValueError("The shared-process worker is only supported in test staging")
        if self.APP_ENV in ("staging", "production") and (self.DEBUG or self.JWT_SECRET_KEY.startswith("CHANGE_ME") or len(self.JWT_SECRET_KEY) < 32):
            raise ValueError("Hosted environments require debug off and a private signing key")
        if self.APP_ENV == "staging" and (self.PAYMENT_PROVIDER != "paystack" or self.PAYSTACK_MODE != "test" or
                self.AUTO_CREATE_SCHEMA or not self.PUBLIC_ORIGIN or not self.PAYSTACK_WEBHOOK_SECRET.get_secret_value().startswith("whsec_")):
            raise ValueError("Staging requires Paystack test mode, an HTTPS origin and a webhook signing secret")
        if self.APP_ENV == "production" and self.PAYMENT_PROVIDER == "mock":
            raise ValueError("Production requires a real payment provider")
        if self.PAYMENT_PROVIDER == "paystack":
            if not self.paystack_key_matches_mode():
                raise ValueError("Paystack secret key does not match the configured mode")
            if self.PAYSTACK_MODE == "live" and not self.PAYSTACK_CALLBACK_URL.startswith("https://"):
                raise ValueError("Live payments require an HTTPS callback URL")
            if self.PAYSTACK_MODE == "live" and self.APP_ENV != "production":
                raise ValueError("Live payments require a separately configured production environment")

    def paystack_key_matches_mode(self):
        # Restricted backend credentials use the same Bearer API contract.
        key = self.PAYSTACK_SECRET_KEY.get_secret_value()
        return any(key.startswith(prefix) and len(key) > len(prefix)
                   for prefix in (f"sk_{self.PAYSTACK_MODE}_", f"rk_{self.PAYSTACK_MODE}_"))


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
