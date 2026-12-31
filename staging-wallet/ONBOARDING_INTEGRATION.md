# Two-step onboarding integration

Implemented the supplied account and identity screens while retaining the
existing challenge-based OTP, PIN, ledger, and Paystack flows.

- Account details: full name, case-insensitive username, email, normalized phone,
  password visibility and strength rules, and configured OTP delivery channels.
- Debounced username availability is advisory; database uniqueness handles races.
- Identity: NIN or driver's license format checks, explicit unchecked consent,
  consent version/time, and encrypted storage. Format validation does not verify
  identity. No government verification service is called.
- New accounts remain submitted/awaiting verification at KYC level 0. Only the
  last four ID characters appear in user/admin responses; raw IDs, ciphertext,
  and duplicate fingerprints are excluded. Validation responses do not echo
  rejected input, and database logs hide query parameters.
- A sequence assigns unique ten-digit internal wallet identifiers. They are not
  bank account numbers and do not promise bank transfer funding.
- Email or username login is supported. SMS is unavailable until a delivery
  provider is configured. Existing email clients retain the same login field.
- Migration 004 preserves legacy users and balances, assigns wallet numbers,
  and records no identity submission or consent for existing accounts.

## Validation

Focused backend auth/email tests: 44 passed. Onboarding and staging migration
tests: 36 passed. Frontend tests: 10 passed. Production frontend build passed.
Full backend regression suite: **243 passed** in 315.96 seconds. Dependency
deprecation warnings remain in Starlette/python-jose; there were no failures.

An isolated local PostgreSQL preview passed browser signup, invalid NIN rejection,
required consent, OTP verification, username login, and pending identity status
with a masked ID. Synthetic data only was used; OTP delivery was captured locally
and no external email was sent. A 390px mobile viewport fit without horizontal
overflow. Existing Paystack mode remains test.

## Release setup and limits

This change is prepared for staging; it has not been deployed. The Blueprint
requires `DATA_ENCRYPTION_KEY` and `IDENTITY_FINGERPRINT_KEY` as independent manual
secrets. See `zionhiltpay/STAGING.md` (or `staging-wallet/STAGING.md` in Git).
Keep them persistent and securely backed up. Missing keys block signup rather
than storing plaintext or reusing another credential.

Identity review/provider integration, retention/deletion policy, and key rotation
with data migration remain separate work before production identity collection.
No identity is marked verified and no KYC limits are increased by this release.
