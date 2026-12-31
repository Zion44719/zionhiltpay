# Free Paystack staging preview on Render and Neon

The user selected free services only and chose Neon for Postgres. The active
Blueprint creates a **free Render web service**, with an external Neon database
and the payment worker running inside the web
process while it is awake. No separate paid worker or paid database is requested.
This provides a stable HTTPS hostname for a preview, **not always-on staging**.
Render sleeps free web services after 15 idle minutes; cold starts take about a
minute. Neon's free tier has no time limit, but has storage/compute/egress quotas
and scales compute down when idle. Payment processing
pauses while the service sleeps, and webhook attempts can time out during startup.
See https://render.com/docs/free and https://neon.com/pricing. No artificial keep-alive is configured.

The reviewed wallet build lives under `staging-wallet/` on the repository's
`staging` branch, alongside the unchanged root application. The root `render.yaml`
on that branch is copied from this project's `render.staging.yaml`.

The Docker web service serves both the React frontend and API. Neon connections
require certificate/hostname verification and SCRAM channel binding. No local
test balances, customers, passwords, or database files are uploaded. The application and worker share the same
database and provider configuration; migrations use an advisory lock and a
checksum history so concurrent starts and restarts are safe.

`APP_ENV=staging` requires debug off, a private signing key, explicit migrations,
an HTTPS origin, a webhook signing secret, and Paystack **test mode**. Live keys
and mock funding are rejected. The frontend displays a staging banner and uses
same-origin API requests. OTPs cannot be printed in hosted logs. Configure Resend
HTTPS email delivery before testing new-user registration; SMS stays disabled.
Render free services block the usual SMTP ports. No staging user
is seeded with a fixed password.

## Email OTP delivery

Set `EMAIL_PROVIDER=resend`, `RESEND_API_KEY` (a sending-only key), and
`EMAIL_FROM` to a sender permitted by the Resend account. Supply the key securely
through Render's Environment page, never Git or chat. The adapter uses HTTPS,
15-second timeouts, no redirects, and no automatic retries. Rejected sends,
timeouts, and invalid acknowledgments return a generic 503 and roll back signup;
OTP codes never fall back to hosted logs.

The active staging Blueprint now selects Resend and the sender
`ZionhiltPay Staging <no-reply@zionkore.site>`. Its API key remains a manual secret.
The domain must finish Resend verification before signup can deliver an OTP.

For an initial account-owner-only test, Resend's `onboarding@resend.dev` sender
can send to the Resend account's own address. Sending to other recipients needs
a verified sending domain. Verify this restriction before the live delivery test.
Provider acceptance is not proof of inbox delivery: complete signup using the
actual delivered code, then test login and Paystack test checkout. Keep
`PAYSTACK_MODE=test` throughout. Do not verify the customer directly in the DB.

The active Render compute plan is `free`; Neon must use its Free plan. The earlier continuous-resource proposal
was declined and is not being applied. `deploy/render.persistent.example.yaml` is
an inactive reference only; do not apply it without a new budget decision.

## Secrets and deployment

Identity onboarding requires two independent persistent secrets before deploying
this release: `DATA_ENCRYPTION_KEY` (a Fernet key generated with
`cryptography.fernet.Fernet.generate_key()`) and `IDENTITY_FINGERPRINT_KEY`
(at least 32 bytes of independently generated random secret text). Save both in
the staging service environment, with the existing Resend and Paystack test keys.
Do not reuse JWT or provider keys. Never commit or print these values.

The application encrypts ID numbers with Fernet and uses a separate keyed
fingerprint to enforce duplicate submission constraints. Missing or malformed
keys disable new registration; existing login and wallet operations remain
available. Keep these keys across redeployments and back them up securely apart
from database backups. Replacing either key without a planned data migration
can make stored IDs unreadable or invalidate duplicate detection. Key rotation
and an identity review/verification provider are future work.

Deployment migration `004_identity_onboarding.sql` adds usernames, identity
submission/consent metadata, and database-generated internal wallet numbers.
Legacy accounts keep their balances, have no invented identity consent, and
receive a stable internal wallet number. These numbers are not bank accounts or
Paystack dedicated virtual accounts. New ID submissions remain `submitted` with
KYC level 0; OTP verification verifies the contact channel only.

The Blueprint generates a separate JWT signing key. It prompts for the existing
**test** `PAYSTACK_SECRET_KEY` and `PAYSTACK_WEBHOOK_SECRET`, plus `DATABASE_URL`
and `SYNC_DATABASE_URL`. The shared
worker uses those same environment values; never commit either value.
Staging has a new database; the local test database is preserved.

Use a dedicated, empty Neon staging database or branch. `SYNC_DATABASE_URL` must
use a direct endpoint (no `-pooler` hostname), because deployment migrations hold
a session-level advisory lock. `DATABASE_URL` may use a pooled or direct endpoint;
the initial small preview can use the same direct URL for both. The application
selects psycopg 3 for asynchronous Neon connections and psycopg2 for migration
connections. It preserves `channel_binding=require`, enforces `sslmode=verify-full`,
and supplies a local trusted CA bundle at runtime. Supply raw Neon URLs to Render;
do not copy a local machine's expanded certificate file path into hosted settings.
Never put either connection URL in Git or chat.

Render's API can approve a reviewed Blueprint plan with `manualEnvVars` using
`POST /v1/blueprints/{blueprintId}/approve`. Read the two provider secrets from
local protected configuration into that API request; do not paste them into chat
or visible tool arguments. Alternatively approve in the Render Dashboard and
configure the web service environment there. Deployments can fail until both
required values are set. Changing referenced service env vars later requires a
Blueprint sync to refresh dependent values.

Use the service URL returned by Render, not a guessed hostname:

- Frontend: `https://<actual-service>.onrender.com/`
- Readiness: `/api/ready` (database connectivity, environment and test mode)
- Paystack test webhook: `/api/payments/webhooks/paystack`
- Checkout callback: `/deposit`, derived from `PUBLIC_ORIGIN`

Create a new dedicated Paystack **test** webhook endpoint for staging after the
service is live. Subscribe to the payment events and send a genuine Paystack ping.
Verify wrong signatures return 401 and the worker completes queued reconciliation
or a synthetic test deposit. Check deploy status, runtime errors and stored worker
results; a queued deploy is not a successful deployment.

Only after staging delivery works, pause the old local-tunnel test endpoint and
stop the temporary tunnel/relay. Keep the local API/database available as needed.
Do not change Paystack live settings or the existing site on `main`.

## Commands inside the deployment image

```sh
python -m scripts.deploy_database
python -m scripts.staging web
python -m scripts.staging worker
```

The web service has a database-backed readiness check that also fails if the
shared worker stops. The worker is a managed background task while the free web
process is awake; it is cancelled cleanly during shutdown. On wake/restart, the
persisted references, leases and reservations support recovery. This does not
remove Render's idle sleep or Neon's free usage limits.
