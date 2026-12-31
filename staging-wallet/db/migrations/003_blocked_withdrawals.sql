BEGIN;
-- Existing attempts lack durable rejection evidence. Keep them uncertain until
-- an operator reconciles the old attempt history; HTTP 400 alone proves nothing.
ALTER TABLE payment_intents ADD COLUMN IF NOT EXISTS submission_uncertain BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE payment_intents ALTER COLUMN submission_uncertain SET DEFAULT FALSE;
ALTER TABLE payment_intents ADD COLUMN IF NOT EXISTS blocked_reason VARCHAR(80);
COMMIT;
