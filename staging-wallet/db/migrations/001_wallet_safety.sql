-- Existing installations: run once with psql -v ON_ERROR_STOP=1 -f <this file>.
-- Fails rather than merging duplicate accounts or changing historical money.
BEGIN;

CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_account_type_currency
    ON accounts (account_type, currency) WHERE user_id IS NULL;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                   WHERE conrelid = 'accounts'::regclass AND conname = 'ck_account_nonnegative') THEN
        ALTER TABLE accounts ADD CONSTRAINT ck_account_nonnegative
            CHECK (account_type = 'external_gateway' OR balance >= 0);
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS idempotency_records (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id),
    key VARCHAR(128) NOT NULL,
    operation VARCHAR(24) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    transaction_id UUID REFERENCES transactions(id),
    status_code SMALLINT,
    response_body JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_idempotency_user_key UNIQUE (user_id, key),
    CONSTRAINT ck_idempotency_response CHECK ((status_code IS NULL) = (response_body IS NULL))
);

COMMIT;
