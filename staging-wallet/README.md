<div align="center">

# ZionhiltPay

**A digital wallet that pays you back on every transaction — and quietly insures your devices while you spend.**

*Powered by Zionhilt · Full-Stack & Security Systems Engineering*

</div>

---

## What is ZionhiltPay?

Paystack hosted checkout, bank withdrawals, durable crash recovery, and settlement reconciliation
are implemented behind `PAYMENT_PROVIDER=paystack`. The default mock remains for development.
See [PAYMENTS.md](PAYMENTS.md) for configuration, worker/migration steps, API changes, recovery
behavior, accounting policy, and the remaining live-account verification steps.

ZionhiltPay is a full-stack digital wallet built on a real **double-entry ledger**. Every deposit,
transfer, and withdrawal is recorded as a balanced set of debits and credits — the same accounting
discipline real banks and payment processors use — so balances are always auditable and provably
correct.

On top of that ledger, ZionhiltPay layers two things most wallets don't offer:

- **Transaction rewards** — a share of the fee on every transfer/withdrawal comes back to the user
  as cashback, credited automatically to a separate reward wallet.
- **Device insurance, funded by your own spending** — a further share of every fee builds up in a
  personal insurance pool. Register a phone or laptop, and if it's later lost, stolen, or damaged,
  you can file a claim against the coverage you've already accrued — no separate premium payments.

> **Roadmap note — v1.1:** MAC-address based device tracking (to help locate a lost/stolen device)
> is scoped for v1.1. The database schema and device model already include the `mac_address`,
> `last_seen_at`, and `last_seen_location` fields so this ships without a migration later, but no
> tracking logic runs against them in v1.0.

---

## Table of contents

1. [Architecture](#architecture)
2. [Tech stack](#tech-stack)
3. [Getting started (Docker)](#getting-started-docker)
4. [Getting started (manual / local dev)](#getting-started-manual--local-dev)
5. [Usage guide](#usage-guide)
6. [How the economics work](#how-the-economics-work)
7. [Security](#security)
8. [Testing](#testing)
9. [Project structure](#project-structure)
10. [Contributing](#contributing)
11. [Support / donations](#support--donations)
12. [License](#license)

---

## Architecture

```
                                   ┌────────────────────┐
                                   │   React Frontend    │
                                   │  (Vite + Tailwind)  │
                                   └──────────┬───────────┘
                                              │ REST / JSON, JWT bearer auth
                                   ┌──────────▼───────────┐
                                   │    FastAPI Backend    │
                                   │ ─────────────────────  │
                                   │ auth · wallet · devices│
                                   │ admin · fraud · rewards│
                                   └──────────┬───────────┘
                                              │ SQLAlchemy (async)
                                   ┌──────────▼───────────┐
                                   │      PostgreSQL        │
                                   │ double-entry ledger,   │
                                   │ users, devices, audit  │
                                   └────────────────────────┘
```

**The ledger is the core.** `backend/app/services/ledger.py` is the *only* place in the codebase
allowed to change an account balance. Every money movement is posted as a matched set of debit/credit
`ledger_entries` tied to one `transactions` row, and the service refuses to finalize a transaction
whose entries don't sum to zero — so a bug in fee-splitting logic fails loudly instead of silently
corrupting balances.

---

## Tech stack

| Layer | Technology |
|---|---|
| Backend | FastAPI, SQLAlchemy 2.0 (async), PostgreSQL 16, Pydantic v2 |
| Auth | JWT (access + rotating refresh tokens), bcrypt password/PIN hashing |
| Frontend | React 18, Vite, Tailwind CSS, React Router |
| Payments | Paystack hosted checkout and bank transfers; development mock |
| OTP delivery | Console/log by default; pluggable SMTP (email) and Termii/Twilio (SMS) |
| Infra | Docker, Docker Compose, Nginx (frontend static serving) |

---

## Getting started (Docker)

This is the fastest way to run the entire stack — Postgres, backend, and frontend — with one command.

### Prerequisites
- Docker and Docker Compose installed

### Steps

```bash
# 1. Clone/copy the project, then from the project root:
cd zionhiltpay

# 2. Set up backend environment variables
cp backend/.env.example backend/.env
# Edit backend/.env and set a strong JWT_SECRET_KEY, at minimum:
#   python -c "import secrets; print(secrets.token_urlsafe(48))"

# 3. Bring up the full stack
docker compose up --build
```

Once it's up:
- Frontend: **http://localhost**
- Backend API: **http://localhost:8000**
- Interactive API docs (Swagger): **http://localhost:8000/docs**
- Postgres: **localhost:5432** (user/pass/db: `zionhilt` / `zionhilt` / `zionhiltpay`)

### Create your first admin account

The platform intentionally has **no public registration path to the admin role**. Bootstrap the
first admin from the CLI, inside the running backend container:

```bash
docker compose exec backend python -m scripts.create_admin \
  --email admin@yourdomain.com \
  --password "ChangeThisStrongPassword123" \
  --name "Your Name" \
  --phone +2348000000000 \
  --super
```

Log in at `/login` with those credentials, then visit `/admin`.

---

## Getting started (manual / local dev)

If you'd rather run each piece directly:

### Backend

```bash
cd backend
python -m venv venv && source venv/bin/activate     # or your preferred venv tool
pip install -r requirements.txt

cp .env.example .env
# point DATABASE_URL / SYNC_DATABASE_URL at your local Postgres instance

uvicorn app.main:app --reload
```

The backend creates its own tables on startup as a dev convenience (`Base.metadata.create_all`).
For a schema that matches production exactly, load `db/schema.sql` directly into Postgres before
first run:

```bash
createdb zionhiltpay
psql -d zionhiltpay -f db/schema.sql
```

### Frontend

```bash
cd frontend
npm install
cp .env.example .env   # set VITE_API_BASE_URL if backend isn't on localhost:8000
npm run dev
```

Visit **http://localhost:5173**.

---

## Usage guide

### As a user
1. **Register** with your name, email, phone, and a password — choose whether OTP codes come via
   email or SMS.
2. **Verify** the 6-digit OTP (in local/dev mode, codes are printed to the backend console logs
   instead of being sent, so you don't need real email/SMS credentials to try it out).
3. **Log in**, then set a **4–6 digit transaction PIN** — separate from your password, required for
   every transfer and withdrawal.
   Use **Change PIN** on the dashboard to change an existing PIN; the current PIN is required.
4. **Fund your wallet** via Deposit (simulated through the mock payment gateway).
5. **Send money** to another user by email or phone number — a share of the fee comes back to you
   as reward cashback and device-insurance coverage, automatically.
6. **Register a device** (phone/laptop/tablet) under Devices & Insurance to start building coverage.
7. If a registered device is lost, stolen, or damaged, **file a claim** — payouts are capped at your
   accrued insurance balance and a max coverage ratio of the device's estimated value.

### As an admin
- **Overview** — live platform stats: user counts, total wallet/reward/insurance liabilities,
  platform revenue, transaction volume, open fraud flags, pending claims.
- **Users** — search, freeze/unfreeze accounts.
- **Fraud flags** — review and resolve rule-triggered flags (velocity limits, large-amount
  transactions, new-account risk).
- **Insurance claims** — approve (with optional partial payout amount) or reject pending claims.
- **Config** *(super_admin only)* — live-tune reward rate, insurance contribution rate, transaction
  fee rate, withdrawal fee, and fraud thresholds without a redeploy.

### Wallet concurrency and retries

`POST /api/wallet/deposit`, `/transfer`, and `/withdraw` require an `Idempotency-Key` header
(16–128 letters, digits, `.`, `_`, `:`, or `-`; a random UUID is suitable). Use one key for one
intentional payment and reuse it for retries of that payment. Keys are scoped to the authenticated
user across all three operations. Reusing a key with a different operation, amount, recipient,
bank details, or narration returns HTTP 409. Amounts accept positive decimal values with at most
two decimal places; nonfinite, sub-cent, and out-of-range inputs return HTTP 422.

The original HTTP status and response body are saved in PostgreSQL in the same transaction as
the business result and ledger entries. Replays include `Idempotency-Replayed: true` and never
post money or call the mock provider again. Completed payments, gateway declines, fraud blocks,
and insufficient-funds results are retained. A fresh intentional attempt after a terminal failure
needs a new key. Invalid PINs, malformed requests, and recipient validation failures do not consume
the key. An unexpected failure rolls back both the key reservation and database postings.

Replays require the original authenticated owner, but do not recheck the transaction PIN because
they move no funds. PIN values are excluded from the payment fingerprint and are never stored in
idempotency records. The frontend coalesces simultaneous submissions and preserves a key in
session storage after network, server, authentication, conflict, or throttle errors. It stores only
a fingerprint and key, retains them across reloads within the tab session, and clears the pending
key after a definitive response. Closing the tab/clearing session storage loses this client retry
state; check transaction history before recreating an uncertain payment.

Ledger postings lock the transaction and the complete affected account set in UUID order, refresh
balances under those locks, and post all legs within a savepoint. They preserve nonnegative customer, incentive, and revenue balances, and validate the persisted
debit/credit sum before completion. Clearing, bank cash, and provider expense accounts use the
explicit signed convention described in PAYMENTS.md. Customer wallets, rewards, coverage, and shared platform accounts all use this path.
Claim review locks the claim as well, preventing duplicate payouts of one claim. Distinct claims
compete against the same locked coverage balance.

Existing databases must apply the upgrade before running the updated backend (from the project
root, with PostgreSQL connection credentials configured for `psql`):

```bash
psql -d zionhiltpay -v ON_ERROR_STOP=1 -f db/migrations/001_wallet_safety.sql
```

The migration is repeatable and adds the platform-account unique index, nonnegative-balance
constraint, and idempotency result table. It fails if existing duplicate platform accounts or
invalid negative balances need investigation; it never merges accounts or changes money.
`db/schema.sql` and ORM metadata include these structures for fresh installations.
`create_all` does not upgrade existing constraints. Audit pre-existing balances against ledger
totals separately; these fixes prevent new races and do not repair historical discrepancies.

The Paystack path now uses durable intents, reservations, leased workers, authenticated webhook
queues, verified completion, and settlement reconciliation. See [PAYMENTS.md](PAYMENTS.md).
The synchronous inline gateway path remains for development mocks only. Paystack test-mode
end-to-end verification, provider credentials, deployment monitoring, and bank-statement checks
are still required before activating a live pilot.

---

## How the economics work

Every transfer and withdrawal charges a fee. That fee is split three ways, computed in
`backend/app/services/rewards.py`:

```
fee_amount              = amount × fee_rate (+ flat_fee for withdrawals)
reward_amount            = amount × reward_rate            → credited to sender's reward wallet
insurance_contribution   = fee_amount × insurance_rate      → credited to sender's insurance pool
platform_net              = fee_amount − reward − insurance  → kept as platform revenue
```

A safety guard ensures `reward_amount + insurance_contribution` can never exceed `fee_amount` — the
platform never pays out more than it collects. Default rates (all live-tunable by a super_admin):

| Parameter | Default |
|---|---|
| Reward rate | 0.50% of transaction amount |
| Insurance contribution rate | 1.00% of the fee collected |
| Transfer fee rate | 1.50% of transaction amount |
| Withdrawal flat fee | ₦25.00 |

---

## Security

Security was treated as a first-class requirement throughout, not bolted on:

- **Double-entry ledger with hard balance checks** — a transaction is only marked `completed` if
  its debits and credits sum to exactly zero; otherwise the whole operation rolls back.
- **Password & PIN hashing** — bcrypt, via `passlib`, with the transaction PIN cryptographically
  namespaced separately from the login password so a leak of one hash space can't be replayed
  against the other.
- **PIN lockout** — repeated wrong PIN attempts lock transaction authorization for a cooldown
  period.
- **JWT access + rotating refresh tokens** — short-lived access tokens (15 min default); refresh
  tokens are stored server-side *hashed*, rotated on every use, and individually revocable.
- **Challenge-bound registration OTP**, with persistent attempt limits, expiry, server-side resend
  cooldowns, and single-use verification. Only the delivery channel is marked verified. Real
  provider failures return an error; console OTP delivery is rejected in production.
- **Rule-based fraud detection** — velocity limits, large-amount thresholds, and new-account risk
  scoring, with high/critical severity flags blocking a transaction pending manual review rather
  than silently allowing it.
- **Immutable audit log** — every sensitive action (login, PIN changes, transfers, admin actions,
  freezes, config changes) is recorded to an append-only `audit_logs` table; the ledger's own
  `ledger_entries` table is similarly append-only at the database level (`UPDATE`/`DELETE` are
  no-ops via Postgres rules).
- **Role-based access control** — `user` / `admin` / `super_admin`, with platform-economics config
  changes gated behind `super_admin` specifically.
- **Rate limiting** on auth and OTP endpoints to blunt brute-force and abuse.
- **Security headers** (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, HSTS in
  production) applied to every response.
- **Input validation** at the schema layer (Pydantic) for every request — phone format, password
  strength, PIN format, amount bounds, NUBAN account number format, etc.
- **No secrets in source** — all credentials and keys are environment-variable driven; `.env` is
  git-ignored, only `.env.example` templates are committed.

If you find a security issue, please see [Support / donations](#support--donations) below for
contact — do not open a public issue for anything that could be actively exploited.

---

## Testing

```bash
cd backend
pip install -r requirements.txt pytest
pytest tests/ -v
```

Included unit tests cover the fee-split economics (`test_rewards.py`) and core security primitives
— password/PIN hashing, OTP hashing, JWT round-tripping (`test_security.py`).

`test_auth_flows.py` and `test_wallet_safety.py` run API integration tests against PostgreSQL. Set `TEST_DATABASE_URL` to a
disposable PostgreSQL database; the tests create and remove a unique schema and do not reset the
public schema. Without this variable those integration tests are skipped. For example, in PowerShell
from `backend/`:

```powershell
$env:TEST_DATABASE_URL = 'postgresql://test_user:test_password@127.0.0.1:55432/postgres'
python -m pytest tests/ -q
```

These tests cover email/SMS signup, challenge expiry and consumption, resend cooldowns and races,
delivery failure rollback, PIN setup/change, shared lockouts on payment routes, concurrent PIN
attempts, and authorized mock transfers/withdrawals. Wallet safety tests additionally cover concurrent money movements, request replay/conflicts,
failed postings, and migration repeatability. Live payment and delivery providers are not
exercised by this suite. Run frontend retry tests with `npm test` from `frontend/`.

The signup API returns `challenge_id`, `otp_channel`, `target`, `code_length`, `expires_at`, and
resend timing. Verify with `POST /api/auth/otp/verify` and
`{"challenge_id":"<uuid>","code":"<code>"}`; resend with `POST /api/auth/otp/resend` and
`{"challenge_id":"<uuid>"}`. Resend returns a new challenge and invalidates previous codes.
Email/phone overrides and non-registration purposes are rejected. An unverified login with the
correct password returns HTTP 403 with `detail.code=verification_required` and challenge details,
allowing signup to resume without exposing this information for incorrect credentials.

`POST /api/auth/pin/set` is initial setup only; it rejects an existing PIN with HTTP 409.
`POST /api/auth/pin/change` requires `current_pin`, `pin`, and `confirm_pin`. PIN failures share the
same persisted counter across verification, change, transfer, and withdrawal; reaching the configured
limit returns HTTP 423 and blocks correct PINs too until the cooldown expires. PIN recovery after
forgetting the current PIN is not implemented yet; do not use initial setup as a recovery mechanism.

---

## Project structure

```
zionhiltpay/
├── db/
│   └── schema.sql              # Full PostgreSQL schema (source of truth)
├── backend/
│   ├── app/
│   │   ├── core/                # config, database session, security, rate limiting
│   │   ├── models/               # SQLAlchemy ORM models
│   │   ├── schemas/               # Pydantic request/response schemas
│   │   ├── services/               # ledger, OTP, fraud, rewards, payment gateway, audit
│   │   ├── api/                     # routers: auth, wallet, devices, admin
│   │   └── main.py                   # FastAPI app entrypoint
│   ├── scripts/create_admin.py         # CLI to bootstrap admin accounts
│   ├── tests/                            # pytest unit tests
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/
│   ├── src/
│   │   ├── pages/                # route-level pages (incl. pages/admin/)
│   │   ├── components/            # shared UI primitives
│   │   ├── context/                 # AuthContext
│   │   ├── services/                 # API client + endpoint groupings
│   │   └── utils/                      # formatting helpers
│   ├── package.json
│   └── Dockerfile
├── docker-compose.yml
└── README.md
```

---

## Contributing

Contributions, bug reports, and feature suggestions are welcome.

1. Fork the repository and create a feature branch: `git checkout -b feature/your-feature`
2. Keep changes focused — one concern per pull request.
3. If you touch the ledger, wallet, or fraud logic, add/update tests in `backend/tests/` and confirm
   `pytest tests/ -v` passes.
4. If you touch the schema, update **both** `db/schema.sql` and the corresponding SQLAlchemy model
   in `backend/app/models/` — they're expected to stay in sync.
5. Follow the existing code style (type-annotated Python, functional React components).
6. Open a pull request describing what changed and why.

Please don't include real credentials, API keys, or production data in any commit or PR.

---

## Support / donations

ZionhiltPay is built and maintained by **Zionhilt** — Full-Stack & Security Systems Engineering,
based in Lagos, Nigeria, covering software development, security tooling, OSINT, and computer
repair/technology services.

If this project has been useful to you and you'd like to support continued development:

**Bitcoin (BTC):** `bc1q-your-btc-address-here`

*(Replace the placeholder above with your actual BTC address before publishing.)*

For business inquiries, security consulting, or custom engineering work, reach out through the
Zionhilt channels you already use.

---

## License

This project is provided as-is for educational and portfolio purposes. Before using any part of
this codebase in a production financial system, ensure compliance with applicable financial
services regulation in your jurisdiction (in Nigeria, this includes CBN licensing requirements for
payment service providers) and have the security architecture independently audited. Nothing in
this repository constitutes legal, financial, or regulatory advice.

---

<div align="center">

**ZionhiltPay** — Send, save, and self-insure.
*Powered by Zionhilt.*

</div>
