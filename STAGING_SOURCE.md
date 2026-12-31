The reviewed MVP build is under `staging-wallet/` and is now included on both
`main` and `staging`. It contains the authentication, wallet concurrency,
idempotency, Paystack, recovery/reconciliation, and encrypted onboarding work.

The existing Render preview still deploys from the `staging` branch with
auto-deploy off. Merging source into `main` does not change that staging service
or activate live payments. The earlier root application is retained separately.

See `staging-wallet/STAGING.md` for configuration and operating instructions,
`staging-wallet/ONBOARDING_INTEGRATION.md` for onboarding verification, and
`staging-wallet/SYNTHETIC_SETTLEMENT_VERIFICATION.md` for sandbox receipt coverage.
The source ZIP mirrors the repository and excludes secrets, dependencies, build
output, and private local test state.

An older tracked `backend/.env` and Python bytecode were removed from the current
source snapshot. Git history remains unchanged. The subsequent JWT audit found
no use of the exposed signing key in staging or either running local app; its
remaining inactive legacy configuration was rotated. One stored legacy local ID
was re-encrypted with a new independent key and an updated duplicate fingerprint,
preserving readability and business data. Staging already used different keys.

See `staging-wallet/review/JWT_KEY_AUDIT.md` and
`staging-wallet/review/IDENTITY_KEY_ROTATION.md` for scope and verification.
Only redacted audit documentation and source exclusion rules are published.
Keys, recovery plans, ID exports, local state, and all recovery backups stay
outside Git and source ZIPs. Git ignore rules cover private recovery directories,
environment overrides, private-key files, and database artifacts. The historical
compromised keys must never be reused. Paystack staging remains in test mode.
