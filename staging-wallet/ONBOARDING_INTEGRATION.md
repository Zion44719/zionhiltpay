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

This change is deployed to staging. `DATA_ENCRYPTION_KEY` and
`IDENTITY_FINGERPRINT_KEY` were independently generated and saved to the existing
Render service without replacing other environment variables. An ignored local
backup is at `.cache/render-deploy/identity-storage.json`; values are never
committed or included in this report. See `zionhiltpay/STAGING.md` (or
`staging-wallet/STAGING.md` in Git). Keep the keys persistent and securely backed
up. Missing keys block signup rather than storing plaintext or reusing another
credential.

Identity review/provider integration, retention/deletion policy, and key rotation
with data migration remain separate work before production identity collection.
No identity is marked verified and no KYC limits are increased by this release.

## Hosted verification, 2026-12-31

- Application commit: `53e89fcd7b639f810c2f6b2f2ec383858e121c50`.
- Render deploy: `dep-dcrcniss728c73dg3n10`, live at 21:41:34 UTC.
- Existing free web service and Neon configuration retained; auto-deploy is off.
- Startup logs confirm deployment migrations completed; HTTPS readiness confirms
  staging, test payments, database connectivity, and healthy embedded worker.
- Registration options advertise encrypted identity submission and email; SMS is
  disabled. The hosted signup screen shows both the new account fields and the
  test-payments banner.
- A synthetic ID was submitted with explicit consent to a fresh account using
  a plus-address alias of the user's selected Gmail inbox. Missing consent was
  rejected with 422 without echoing ID/password input. Valid signup returned 201,
  pending identity status, and a ten-digit internal wallet number.
- Unverified login returned 403; immediate resend returned 429.
- The user supplied the actual delivered email OTP. Verification returned 200,
  and replay returned 400. No DB flags, stored codes, or logs were used to bypass
  email verification.
- Email and uppercase username logins both returned 200. Authenticated profile
  confirmed verified email, unchanged wallet number, submitted identity at KYC
  level 0, and last-four-only ID output with no ciphertext/fingerprint fields.
- Authenticated payment configuration confirmed Paystack, NGN, and test mode.
  This run did not initiate deposits, withdrawals, or live transactions.
- The deployment-window application log query returned no error/critical entries.

Staging URL: https://zionhiltpay-staging-api-z0e5.onrender.com/register

The subsequent NGN 100 Paystack test deposit and hosted reconciliation checks
passed. Results and settlement-coverage limits are recorded in
`STAGING_ONBOARDING_PAYMENTS_E2E.md`.
