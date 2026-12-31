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
source snapshot. This does not erase Git history. Rotate any deployed JWT signing
key that was sourced from that historical environment file. Existing staging
credentials are managed separately and were not changed by this source merge.
