import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal
from pydantic import BaseModel, field_validator, ConfigDict, Field, model_validator
from app.schemas.auth import Pin

Money = Annotated[Decimal, Field(gt=0, max_digits=18, decimal_places=2, allow_inf_nan=False)]


class WalletBalanceOut(BaseModel):
    wallet_balance: float
    reward_balance: float
    insurance_balance: float
    reserved_balance: float = 0
    ledger_balance: float = 0
    currency: str = "NGN"


class DepositRequest(BaseModel):
    amount: Money = Field(le=5_000_000)
    narration: str | None = None
    quote_token: str | None = Field(default=None, max_length=4096)


class TransferRequest(BaseModel):
    recipient_identifier: str  # email or phone number
    amount: Money
    pin: Pin
    narration: str | None = None
    quote_token: str | None = Field(default=None, max_length=4096)


class WithdrawRequest(BaseModel):
    amount: Money
    pin: Pin
    bank_account_number: str | None = None
    bank_code: str | None = None
    beneficiary_id: uuid.UUID | None = None
    narration: str | None = None
    quote_token: str | None = Field(default=None, max_length=4096)

    @field_validator("bank_account_number")
    @classmethod
    def validate_acct(cls, v: str | None) -> str | None:
        if v is not None and (not v.isascii() or not v.isdigit() or len(v) != 10):
            raise ValueError("bank_account_number must be exactly 10 digits (NUBAN)")
        return v

    @model_validator(mode="after")
    def require_destination(self):
        if self.beneficiary_id:
            if self.bank_account_number or self.bank_code:
                raise ValueError("Use the confirmed beneficiary without bank-detail overrides")
        elif not self.bank_account_number or not self.bank_code:
            raise ValueError("A confirmed beneficiary or bank details are required")
        return self


class QuoteRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    operation: Literal['deposit', 'transfer', 'withdraw']
    amount: Money
    recipient_identifier: str | None = Field(default=None, max_length=255)
    beneficiary_id: uuid.UUID | None = None
    bank_account_number: str | None = Field(default=None, pattern=r'^[0-9]{10}$')
    bank_code: str | None = Field(default=None, pattern=r'^[0-9]{3,10}$')
    narration: str | None = Field(default=None, max_length=500)


class TransactionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    reference: str
    type: str
    status: str
    amount: float
    fee_amount: float
    reward_amount: float
    insurance_contribution: float
    currency: str
    narration: str | None
    created_at: datetime
    completed_at: datetime | None
    payment_id: uuid.UUID | None = None
    direction: str | None = None


class TransactionListOut(BaseModel):
    items: list[TransactionOut]
    total: int
    page: int
    page_size: int
