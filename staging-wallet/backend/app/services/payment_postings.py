from decimal import Decimal

from app.models.account import AccountType
from app.services.ledger import get_or_create_account


async def fee_entries(db, user_id, split):
    entries = []
    if split.reward_amount > 0:
        pool = await get_or_create_account(db, AccountType.platform_reward_pool)
        reward = await get_or_create_account(db, AccountType.user_reward, user_id)
        entries.extend([(pool, "C", split.reward_amount), (pool, "D", split.reward_amount),
                        (reward, "C", split.reward_amount)])
    if split.insurance_contribution > 0:
        pool = await get_or_create_account(db, AccountType.platform_insurance_pool)
        insurance = await get_or_create_account(db, AccountType.user_insurance, user_id)
        entries.extend([(pool, "C", split.insurance_contribution), (pool, "D", split.insurance_contribution),
                        (insurance, "C", split.insurance_contribution)])
    if split.platform_net > 0:
        revenue = await get_or_create_account(db, AccountType.platform_revenue)
        entries.append((revenue, "C", split.platform_net))
    return entries


def minor_amount(amount):
    return int(Decimal(str(amount)) * 100)
