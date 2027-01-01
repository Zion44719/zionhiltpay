"""Short-lived review quotes. Payment authorization remains PIN + normal ledger checks."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json

from fastapi import HTTPException
from jose import jwt, JWTError
from app.core.config import settings
from app.services.ledger import q2
from app.services.rewards import compute_fee_split, FeeSplit


def fees_for(operation, amount, config):
    if operation == 'deposit':
        return FeeSplit(Decimal('0'), Decimal('0'), Decimal('0'), Decimal('0'))
    return compute_fee_split(amount=amount,
        fee_rate=config.transaction_fee_rate if operation == 'transfer' else Decimal('0'),
        reward_rate=config.reward_rate if operation == 'transfer' else config.reward_rate / 2,
        insurance_rate=config.insurance_contribution_rate,
        flat_fee=Decimal('0') if operation == 'transfer' else config.withdrawal_fee_flat)


def intent(operation, payload, target):
    fields = ['narration']
    if operation == 'transfer': fields += ['recipient_identifier']
    if operation == 'withdraw': fields += ['beneficiary_id', 'bank_account_number', 'bank_code']
    data = {field: str(getattr(payload, field)) if getattr(payload, field, None) is not None else None for field in fields}
    data.update(operation=operation, amount=format(payload.amount, '.2f'), target=str(target) if target else None)
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def issue_quote(user, operation, payload, split, target=None):
    expires = datetime.now(timezone.utc) + timedelta(minutes=2)
    prices = {name: format(getattr(split, name), '.2f') for name in ('fee_amount','reward_amount','insurance_contribution')}
    token = jwt.encode({'sub':str(user.id), 'type':'payment_quote', 'exp':expires,
        'intent':intent(operation,payload,target), **prices},settings.JWT_SECRET_KEY,algorithm=settings.JWT_ALGORITHM)
    return {'quote_token':token,'expires_at':expires.isoformat(),'operation':operation,'currency':'NGN',
            'amount':format(payload.amount,'.2f'),'total':format(q2(payload.amount+split.fee_amount),'.2f'),**prices}


def validate_quote(user, operation, payload, split, target=None):
    # Preserve existing API clients. The review UI always supplies a quote.
    # A completed idempotent replay is handled before this check, even after expiry.
    if not payload.quote_token: return
    try:
        data = jwt.decode(payload.quote_token,settings.JWT_SECRET_KEY,algorithms=[settings.JWT_ALGORITHM])
        valid = data.get('type') == 'payment_quote' and data.get('sub') == str(user.id)
        valid = valid and data.get('intent') == intent(operation,payload,target)
        valid = valid and all(data.get(name)==format(getattr(split,name),'.2f') for name in ('fee_amount','reward_amount','insurance_contribution'))
        if not valid: raise ValueError
    except (JWTError, ValueError):
        raise HTTPException(409,'Payment details, fees, or quote expiry changed. Review this payment again.') from None
