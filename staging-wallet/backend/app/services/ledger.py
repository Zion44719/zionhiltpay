"""
Ledger service — the single place in the codebase allowed to move money.

Every balance change happens as a *balanced* set of ledger_entries tied to
one transactions row: total debits == total credits, always, enforced here.
No other service should mutate `accounts.balance` directly.

Convention used throughout ZionhiltPay:
  - DEBIT  a wallet  => money LEAVES that wallet
  - CREDIT a wallet   => money ENTERS that wallet
(This mirrors how the platform, not the customer, reads its own books —
 asset accounts increase on debit from the platform's ledger perspective
 is avoided here in favor of the simpler mental model: debit = decrease
 for wallet-type accounts, credit = increase. This is documented and
 applied consistently by `post` below.)
"""
import uuid
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy import select, func, case
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account, AccountType
from app.models.transaction import Transaction, LedgerEntry, TransactionType, TransactionStatus
from app.core.security import generate_reference


class InsufficientFundsError(Exception):
    pass


class LedgerImbalanceError(Exception):
    pass


def q2(value) -> Decimal:
    """Round to 2 decimal places, bankers-safe for currency math."""
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


async def get_or_create_account(
    db: AsyncSession, account_type: AccountType, user_id: Optional[uuid.UUID] = None, currency: str = "NGN"
) -> Account:
    stmt = select(Account).where(
        Account.account_type == account_type,
        Account.user_id == user_id,
        Account.currency == currency,
    )
    result = await db.execute(stmt)
    account = result.scalar_one_or_none()
    if account is None:
        # Only provisioning takes this shared transaction lock. Existing account
        # reads do not. It prevents cross-account creation deadlocks on cold start.
        await db.execute(select(func.pg_advisory_xact_lock(76103, 1)))
        await db.execute(insert(Account).values(
            user_id=user_id, account_type=account_type, currency=currency,
            balance=Decimal("0.00"), is_platform_account=(user_id is None),
        ).on_conflict_do_nothing())
        account = (await db.execute(stmt)).scalar_one()
    return account


class LedgerService:
    """
    Usage:
        ledger = LedgerService(db)
        txn = await ledger.start_transaction(type=..., initiator_user_id=..., amount=...)
        await ledger.post_entries(txn, [(from_acct, "D", amount), (to_acct, "C", amount)])
    """

    def __init__(self, db: AsyncSession):
        self.db = db
        self._locked_accounts: dict[uuid.UUID, Account] = {}
        self._transaction_id = None

    async def start_transaction(
        self,
        type: TransactionType,
        initiator_user_id: Optional[uuid.UUID] = None,
        counterparty_user_id: Optional[uuid.UUID] = None,
        amount: Decimal = Decimal("0.00"),
        fee_amount: Decimal = Decimal("0.00"),
        reward_amount: Decimal = Decimal("0.00"),
        insurance_contribution: Decimal = Decimal("0.00"),
        currency: str = "NGN",
        narration: Optional[str] = None,
        gateway_reference: Optional[str] = None,
        ip_address: Optional[str] = None,
        device_fingerprint: Optional[str] = None,
        metadata: Optional[dict] = None,
    ) -> Transaction:
        if not q2(amount).is_finite() or q2(amount) <= 0:
            raise ValueError("Transaction amount must be positive and finite")
        txn = Transaction(
            reference=generate_reference(),
            initiator_user_id=initiator_user_id,
            counterparty_user_id=counterparty_user_id,
            type=type,
            status=TransactionStatus.processing,
            amount=q2(amount),
            fee_amount=q2(fee_amount),
            reward_amount=q2(reward_amount),
            insurance_contribution=q2(insurance_contribution),
            currency=currency,
            narration=narration,
            gateway_reference=gateway_reference,
            ip_address=ip_address,
            device_fingerprint=device_fingerprint,
            meta=metadata or {},
        )
        self.db.add(txn)
        await self.db.flush()
        return txn

    async def lock_accounts(self, accounts) -> dict[uuid.UUID, Account]:
        ids = {account.id for account in accounts}
        if self._locked_accounts:
            if not ids.issubset(self._locked_accounts):
                raise RuntimeError("Lock the entire account set before posting")
            return self._locked_accounts
        # All callers take the complete set in UUID order. Refreshing under the
        # lock is essential: earlier ORM reads may already contain stale balances.
        result = await self.db.execute(
            select(Account).where(Account.id.in_(ids)).order_by(Account.id)
            .with_for_update().execution_options(populate_existing=True)
        )
        self._locked_accounts = {account.id: account for account in result.scalars()}
        if len(self._locked_accounts) != len(ids):
            raise ValueError("A ledger account is missing")
        return self._locked_accounts

    async def post_entries(self, txn: Transaction, entries) -> Transaction:
        """Post a whole balanced movement or none of it, within a savepoint.

        Account locks persist to the outer commit. A caller can persist a failed
        transaction after a rejected posting without committing any partial legs.
        """
        entries = list(entries)
        await self.db.flush()
        txn = (await self.db.execute(
            select(Transaction).where(Transaction.id == txn.id).with_for_update()
            .execution_options(populate_existing=True)
        )).scalar_one()
        if txn.status != TransactionStatus.processing:
            raise ValueError("Only processing transactions may receive entries")
        self._transaction_id = txn.id
        await self.lock_accounts([account for account, _, _ in entries])
        async with self.db.begin_nested():
            for account, direction, amount in entries:
                await self.post(txn, account, direction, amount)
            await self.finalize(txn)
        return txn

    async def post(self, txn: Transaction, account: Account, direction: str, amount) -> LedgerEntry:
        if txn.status != TransactionStatus.processing:
            raise ValueError("Only processing transactions may receive entries")
        if self._transaction_id != txn.id:
            raise RuntimeError("Use post_entries to lock the transaction before posting")
        if account.id not in self._locked_accounts:
            raise RuntimeError("Lock the entire account set before posting")
        account = self._locked_accounts[account.id]
        amount = q2(amount)
        if not amount.is_finite() or amount <= 0:
            raise ValueError("Ledger entry amount must be positive and finite")
        if direction not in ("D", "C"):
            raise ValueError("direction must be 'D' or 'C'")
        new_balance = account.balance + (amount if direction == "C" else -amount)
        debit_normal = (AccountType.external_gateway, AccountType.platform_payment_expense, AccountType.bank_settlement)
        if account.account_type not in debit_normal and new_balance < account.reserved_balance:
            raise InsufficientFundsError("Insufficient account balance")
        account.balance = new_balance
        entry = LedgerEntry(
            transaction_id=txn.id, account_id=account.id, direction=direction,
            amount=amount, balance_after=new_balance,
        )
        self.db.add(entry)
        await self.db.flush()
        return entry

    async def finalize(self, txn: Transaction) -> Transaction:
        """Validate persisted entries, rather than an in-memory running sum."""
        if txn.status != TransactionStatus.processing:
            raise ValueError("Only processing transactions may be finalized")
        net, count = (await self.db.execute(select(
            func.coalesce(func.sum(case((LedgerEntry.direction == "D", -LedgerEntry.amount),
                                        else_=LedgerEntry.amount)), 0),
            func.count(LedgerEntry.id),
        ).where(LedgerEntry.transaction_id == txn.id))).one()
        if net != 0 or count < 2:
            raise LedgerImbalanceError(f"Transaction {txn.reference} has invalid entries (net={net}, count={count})")
        from datetime import datetime, timezone
        txn.status = TransactionStatus.completed
        txn.completed_at = datetime.now(timezone.utc)
        await self.db.flush()
        return txn

    async def fail(self, txn: Transaction, reason: str = "") -> Transaction:
        txn.status = TransactionStatus.failed
        if reason:
            txn.meta = {**(txn.meta or {}), "failure_reason": reason}
        await self.db.flush()
        return txn
