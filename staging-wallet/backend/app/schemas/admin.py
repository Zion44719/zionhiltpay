import uuid
from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class AdminUserOut(BaseModel):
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
    is_active: bool
    is_frozen: bool
    kyc_level: int
    created_at: datetime


class FreezeAccountRequest(BaseModel):
    reason: str


class ReviewClaimRequest(BaseModel):
    approve: bool
    approved_amount: float | None = None
    review_note: str | None = None


class ResolveFraudFlagRequest(BaseModel):
    resolution_note: str | None = None


class PlatformStatsOut(BaseModel):
    total_users: int
    active_users: int
    frozen_users: int
    total_wallet_balance: float
    total_reward_pool_liability: float
    total_insurance_pool_liability: float
    platform_revenue_balance: float
    total_transactions: int
    transactions_today: int
    open_fraud_flags: int
    pending_claims: int


class ConfigUpdateRequest(BaseModel):
    reward_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    insurance_contribution_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    transaction_fee_rate: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)
    withdrawal_fee_flat: float | None = Field(default=None, ge=0, le=5_000_000, allow_inf_nan=False)
    fraud_velocity_window_minutes: int | None = Field(default=None, ge=1, le=1440)
    fraud_velocity_max_txns: int | None = Field(default=None, ge=1, le=1_000_000)
    fraud_large_amount_threshold: float | None = Field(default=None, gt=0, allow_inf_nan=False)
