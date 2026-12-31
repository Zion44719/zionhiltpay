# Persistent Paystack staging on Render

The reviewed wallet build lives under `staging-wallet/` on the repository's
`staging` branch, alongside the unchanged root application. The root `render.yaml`
on that branch is copied from this project's `render.staging.yaml`.

The Blueprint creates a paid Docker web service serving both the React frontend
and API, a paid background payment worker, and an independent paid Postgres
database with public connections denied. No local test balances, customers,
passwords, or database files are uploaded. The two processes share the same
database and provider configuration; migrations use an advisory lock and a
checksum history so concurrent starts and restarts are safe.

`APP_ENV=staging` requires debug off, a private signing key, explicit migrations,
an HTTPS origin, a webhook signing secret, and Paystack **test mode**. Live keys
and mock funding are rejected. The frontend displays a staging banner and uses
same-origin API requests. OTPs cannot be printed in hosted logs. Configure SMTP
before testing new-user registration; SMS delivery is disabled until a real
provider is selected. No staging user is seeded with a fixed password.

Current minimum continuous resources (checked 2026-12-31): API $7/month,
worker $7/month, database $6/month plus $0.30 for 1 GB storage, approximately
$20.30/month before bandwidth, taxes and any workspace subscription. The free
database is not used because it expires; a sleeping web service does not meet
the persistent webhook requirement. See https://render.com/pricing.

## Secrets and deployment

The Blueprint generates a separate JWT signing key. It prompts only for the
existing **test** `PAYSTACK_SECRET_KEY` and `PAYSTACK_WEBHOOK_SECRET`. The worker
references those values from the API service; never commit either value.
Staging has a new database; the local test database is preserved.

Render's API can approve a reviewed Blueprint plan with `manualEnvVars` using
`POST /v1/blueprints/{blueprintId}/approve`. Read the two provider secrets from
local protected configuration into that API request; do not paste them into chat
or visible tool arguments. Alternatively approve in the Render Dashboard and
configure the API and worker environments there. Deployments can fail until both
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

The web service has a database-backed readiness check and Render manages process
restarts. The worker is a continuous background service, not a cron job or a
request-bound task. A process crash is recovered through the existing persisted
references, leases and reservations.
