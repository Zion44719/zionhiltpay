BEGIN;
CREATE SEQUENCE IF NOT EXISTS wallet_account_number_seq
    MINVALUE 1000000000 MAXVALUE 9999999999 START WITH 1000000000 NO CYCLE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS username VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS account_number VARCHAR(10);
ALTER TABLE users ALTER COLUMN account_number SET DEFAULT nextval('wallet_account_number_seq')::text;
UPDATE users SET account_number = nextval('wallet_account_number_seq')::text WHERE account_number IS NULL;
ALTER TABLE users ALTER COLUMN account_number SET NOT NULL;
ALTER TABLE users ADD COLUMN IF NOT EXISTS id_type VARCHAR(20);
ALTER TABLE users ADD COLUMN IF NOT EXISTS id_number_enc TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS id_number_hash VARCHAR(64);
ALTER TABLE users ADD COLUMN IF NOT EXISTS id_number_last4 VARCHAR(4);
ALTER TABLE users ADD COLUMN IF NOT EXISTS id_submitted_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS identity_consent_at TIMESTAMPTZ;
ALTER TABLE users ADD COLUMN IF NOT EXISTS identity_consent_version VARCHAR(40);
ALTER TABLE users ADD COLUMN IF NOT EXISTS kyc_status VARCHAR(20) NOT NULL DEFAULT 'not_submitted';
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass AND conname='uq_users_username') THEN
        ALTER TABLE users ADD CONSTRAINT uq_users_username UNIQUE (username);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass AND conname='uq_users_account_number') THEN
        ALTER TABLE users ADD CONSTRAINT uq_users_account_number UNIQUE (account_number);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass AND conname='uq_users_id_fingerprint') THEN
        ALTER TABLE users ADD CONSTRAINT uq_users_id_fingerprint UNIQUE (id_type,id_number_hash);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass AND conname='ck_wallet_number_format') THEN
        ALTER TABLE users ADD CONSTRAINT ck_wallet_number_format CHECK (account_number ~ '^[0-9]{10}$');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='users'::regclass AND conname='ck_username_format') THEN
        ALTER TABLE users ADD CONSTRAINT ck_username_format CHECK (username IS NULL OR username ~ '^[a-z][a-z0-9_]{2,19}$');
    END IF;
END $$;
COMMIT;
