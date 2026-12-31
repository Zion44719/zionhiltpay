from pathlib import Path
import uuid

import pytest
from psycopg2.errors import CheckViolation


def test_upgrade_from_old_account_enum_and_schema_is_repeatable(api):
    schema = "migration_" + uuid.uuid4().hex
    root = Path(__file__).resolve().parents[2] / "db/migrations"
    raw = api[1].raw_connection()
    try:
        with raw.cursor() as cursor:
            cursor.execute(f'CREATE SCHEMA "{schema}"')
            cursor.execute(f'SET search_path TO "{schema}"')
            cursor.execute("""
                CREATE TYPE account_type AS ENUM ('user_wallet','user_reward','user_insurance',
                    'platform_revenue','platform_reward_pool','platform_insurance_pool','external_gateway');
                CREATE TABLE users (id UUID PRIMARY KEY);
                CREATE TABLE transactions (id UUID PRIMARY KEY);
                CREATE TABLE accounts (id UUID PRIMARY KEY, user_id UUID, account_type account_type,
                    currency VARCHAR(3) NOT NULL DEFAULT 'NGN', balance NUMERIC(18,2) NOT NULL DEFAULT 0,
                    UNIQUE(user_id, account_type, currency));
            """)
            raw.commit()
            for _ in range(2):
                cursor.execute((root / "001_wallet_safety.sql").read_text(encoding="utf-8"))
                cursor.execute((root / "002_paystack_lifecycle.sql").read_text(encoding="utf-8"))
                cursor.execute((root / "003_blocked_withdrawals.sql").read_text(encoding="utf-8"))
            cursor.execute("INSERT INTO accounts(id, account_type, balance) VALUES (%s, 'platform_payment_expense', -1)", (str(uuid.uuid4()),))
            cursor.execute("SELECT to_regclass('payment_intents'), to_regclass('reconciliation_runs')")
            assert all(cursor.fetchone())
            cursor.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = 'reconciliation_runs'", (schema,))
            assert {"lease_token", "lease_until"}.issubset({row[0] for row in cursor.fetchall()})
            raw.commit()
            with pytest.raises(CheckViolation):
                cursor.execute("INSERT INTO accounts(id, account_type, balance, reserved_balance) VALUES (%s, 'user_wallet', 100, 101)", (str(uuid.uuid4()),))
            raw.rollback()
    finally:
        raw.rollback()
        with raw.cursor() as cursor:
            cursor.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        raw.commit()
        raw.close()


def test_blocked_upgrade_conservatively_preserves_legacy_attempts_and_is_repeatable(api):
    schema = "migration_" + uuid.uuid4().hex
    sql = (Path(__file__).resolve().parents[2] / "db/migrations/003_blocked_withdrawals.sql").read_text()
    raw = api[1].raw_connection()
    try:
        with raw.cursor() as c:
            c.execute(f'CREATE SCHEMA "{schema}"')
            c.execute(f'SET search_path TO "{schema}"')
            c.execute('CREATE TABLE payment_intents(id integer PRIMARY KEY)')
            c.execute('INSERT INTO payment_intents VALUES (1)')
            raw.commit()
            c.execute(sql)
            c.execute('SELECT submission_uncertain FROM payment_intents WHERE id=1')
            assert c.fetchone()[0] is True
            c.execute('INSERT INTO payment_intents(id) VALUES (2)')
            c.execute('UPDATE payment_intents SET submission_uncertain=false WHERE id=1')
            raw.commit()
            c.execute(sql)
            c.execute('SELECT submission_uncertain FROM payment_intents ORDER BY id')
            assert c.fetchall() == [(False,), (False,)]
    finally:
        raw.rollback()
        with raw.cursor() as c:c.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        raw.commit();raw.close()
