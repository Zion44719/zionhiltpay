-- Apply after 001_wallet_safety.sql, before starting backend/worker.
-- Enum values must be committed before PostgreSQL can use them in constraints.
BEGIN;
ALTER TYPE account_type ADD VALUE IF NOT EXISTS 'platform_payment_expense';
ALTER TYPE account_type ADD VALUE IF NOT EXISTS 'bank_settlement';
COMMIT;
BEGIN;
ALTER TABLE accounts ADD COLUMN IF NOT EXISTS reserved_balance NUMERIC(18,2) NOT NULL DEFAULT 0;
ALTER TABLE accounts DROP CONSTRAINT IF EXISTS ck_account_nonnegative;
ALTER TABLE accounts ADD CONSTRAINT ck_account_nonnegative
    CHECK (account_type IN ('external_gateway','platform_payment_expense','bank_settlement') OR balance >= 0);
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'accounts'::regclass AND conname = 'ck_account_reservation') THEN
        ALTER TABLE accounts ADD CONSTRAINT ck_account_reservation
            CHECK (reserved_balance >= 0 AND (reserved_balance = 0 OR (account_type = 'user_wallet' AND reserved_balance <= balance)));
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS payment_beneficiaries (
	id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	mode VARCHAR(8) NOT NULL, 
	fingerprint VARCHAR(64) NOT NULL, 
	recipient_code VARCHAR(80) NOT NULL, 
	account_name VARCHAR(200) NOT NULL, 
	account_last4 VARCHAR(4) NOT NULL, 
	bank_code VARCHAR(20) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_beneficiary_owner_bank UNIQUE (user_id, mode, fingerprint), 
	FOREIGN KEY(user_id) REFERENCES users (id)
);

CREATE TABLE IF NOT EXISTS payment_intents (
	id UUID NOT NULL, 
	user_id UUID NOT NULL, 
	transaction_id UUID NOT NULL, 
	beneficiary_id UUID, 
	mode VARCHAR(8) NOT NULL, 
	operation VARCHAR(16) NOT NULL, 
	provider_reference VARCHAR(50) NOT NULL, 
	amount_minor BIGINT NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	reserved_amount NUMERIC(18, 2) NOT NULL, 
	checkout_url TEXT, 
	provider_status VARCHAR(40), 
	provider_fee_minor BIGINT NOT NULL, 
	reversal_transaction_id UUID, 
	submission_started_at TIMESTAMP WITH TIME ZONE, 
	lease_token UUID, 
	lease_until TIMESTAMP WITH TIME ZONE, 
	next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	attempts INTEGER NOT NULL, 
	last_error VARCHAR(200), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_payment_provider_reference UNIQUE (mode, provider_reference), 
	CONSTRAINT ck_payment_amount CHECK (operation IN ('deposit','withdraw') AND amount_minor > 0 AND reserved_amount >= 0), 
	FOREIGN KEY(user_id) REFERENCES users (id), 
	UNIQUE (transaction_id), 
	FOREIGN KEY(transaction_id) REFERENCES transactions (id), 
	FOREIGN KEY(beneficiary_id) REFERENCES payment_beneficiaries (id), 
	FOREIGN KEY(reversal_transaction_id) REFERENCES transactions (id)
);

CREATE INDEX IF NOT EXISTS ix_payment_intents_next_attempt_at ON payment_intents (next_attempt_at);

CREATE INDEX IF NOT EXISTS ix_payment_intents_status ON payment_intents (status);

CREATE TABLE IF NOT EXISTS payment_events (
	id UUID NOT NULL, 
	mode VARCHAR(8) NOT NULL, 
	digest VARCHAR(64) NOT NULL, 
	event_type VARCHAR(80) NOT NULL, 
	provider_reference VARCHAR(80), 
	received_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (digest)
);

CREATE TABLE IF NOT EXISTS reconciliation_issues (
	id UUID NOT NULL, 
	issue_key VARCHAR(180) NOT NULL, 
	payment_id UUID, 
	code VARCHAR(64) NOT NULL, 
	details JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (issue_key), 
	FOREIGN KEY(payment_id) REFERENCES payment_intents (id)
);

CREATE TABLE IF NOT EXISTS settlement_reports (
	id UUID NOT NULL, 
	mode VARCHAR(8) NOT NULL, 
	provider_id VARCHAR(80) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	currency VARCHAR(3) NOT NULL, 
	gross_minor BIGINT NOT NULL, 
	fees_minor BIGINT NOT NULL, 
	net_minor BIGINT NOT NULL, 
	matched_count INTEGER NOT NULL, 
	item_count INTEGER NOT NULL, 
	discrepancies JSONB NOT NULL, 
	bank_reference VARCHAR(120), 
	bank_transaction_id UUID, 
	checked_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_settlement_provider_id UNIQUE (mode, provider_id), 
	UNIQUE (bank_reference), 
	UNIQUE (bank_transaction_id), 
	FOREIGN KEY(bank_transaction_id) REFERENCES transactions (id)
);

CREATE TABLE IF NOT EXISTS reconciliation_runs (
	id UUID NOT NULL, 
	mode VARCHAR(8) NOT NULL, 
	start_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	end_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	report_count INTEGER NOT NULL, 
	last_error VARCHAR(200), 
	lease_token UUID, 
	lease_until TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id)
);
COMMIT;
