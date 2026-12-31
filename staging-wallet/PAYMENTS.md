# Paystack payments and reconciliation

The Paystack path is implemented for NGN hosted-checkout deposits and confirmed NUBAN bank
withdrawals. The default remains the development mock. No credentials are supplied in source.
Automated provider tests use controlled responses. A real Paystack sandbox account was used
for the partial end-to-end run documented in [the test report](review/PAYSTACK_E2E.md).

1. **Configure test mode**

   Copy `backend/.env.example` to `backend/.env` and configure the following locally. Keep the
   secrets out of chat, source control, screenshots, and logs.

   ```dotenv
   PAYMENT_PROVIDER=paystack
   PAYSTACK_MODE=test
   PAYSTACK_SECRET_KEY=sk_test_<your-test-key>
   PAYSTACK_WEBHOOK_SECRET=whsec_<your-test-signing-secret>
   PAYSTACK_CALLBACK_URL=http://localhost:5173/deposit
   ```

   `PAYSTACK_SECRET_KEY` also accepts a test restricted backend key (`rk_test_…`).
   Grant `transactions:write`, `transfers:write`, `verification:write`, `banks:read`,
   `settlements:read`, and `balance:read` for the deposit/withdrawal/reconciliation
   test. Keep it server-side and choose a short expiry. Test mode rejects live
   credentials and public keys before making a provider request.

   Use the actual frontend URL for the callback (`http://localhost/deposit` for the Compose
   frontend on port 80). Configure a publicly reachable HTTPS webhook URL in Paystack:
   `https://<your-backend>/api/payments/webhooks/paystack`. The callback is a customer navigation
   aid; it never authorizes wallet credit. If the account has not enabled the newer signing-secret
   scheme yet, a legacy `sk_` secret key can verify the documented legacy API-key
   signature. Restricted keys cannot verify that signature: configure a `whsec_`
   signing secret before enabling webhooks. For a polling-only test, leave the
   webhook secret blank and do not configure the webhook URL. Once a signing secret
   is configured, legacy signatures cannot bypass it.

   Test webhooks were configured and exercised on 2026-12-31. See the
   [webhook run report](review/PAYSTACK_WEBHOOK_TEST.md) for genuine delivery,
   exact-event resends, signature failures, duplicates, and controlled ordering.
   To run a local test relay without exposing the rest of the API:

   ```bash
   uvicorn scripts.webhook_relay:app --host 127.0.0.1 --port 8765 --no-access-log
   cloudflared tunnel --url http://127.0.0.1:8765 --protocol http2 --no-autoupdate
   ```

   The relay requires development/test mode and a configured `whsec_` signing
   secret; the normal API must already be listening on loopback port 8000. Create
   a dedicated **test** endpoint using the generated HTTPS hostname plus
   `/api/payments/webhooks/paystack`, subscribe to the required payment events,
   and ping it. A scoped API key needs `webhooks:read` and `webhooks:write` for
   configuration, inspection and resends. The tunnel URL is temporary; update
   that endpoint after a tunnel restart, or pause it when retiring the relay.

   Apply both upgrades to an existing database before starting the new backend:

   ```bash
   psql -d zionhiltpay -v ON_ERROR_STOP=1 -f db/migrations/001_wallet_safety.sql
   psql -d zionhiltpay -v ON_ERROR_STOP=1 -f db/migrations/002_paystack_lifecycle.sql
   psql -d zionhiltpay -v ON_ERROR_STOP=1 -f db/migrations/003_blocked_withdrawals.sql
   ```

   Fresh installs use the updated `db/schema.sql`. The second upgrade commits the new account
   enum values before using them in constraints, adds reserved balances, and creates the durable
   payment, beneficiary, webhook, issue, reconciliation-run, and settlement-report tables.
   Startup `create_all` is not an upgrade substitute.

   Migration 003 records uncertain submissions and explicit provider payout blocks.
   Existing rows are conservatively marked uncertain: an old HTTP 400 alone must
   never authorize cancellation. Re-running this migration preserves reviewed rows.

2. **Run the backend and payment worker**

   From `backend/`, run the API as before and a separate worker process with the same environment:

   ```bash
   uvicorn app.main:app --reload
   python -m scripts.payment_worker
   ```

   With Docker Compose, opt into the worker profile:

   ```bash
   docker compose --profile payments up --build
   ```

   `python -m scripts.payment_worker --once` drains up to 50 due payment jobs and checks
   reconciliation work once. `--reconcile-only --from 2026-12-01T00:00:00+00:00
   --to 2026-12-30T00:00:00+00:00` backfills an explicit interval. Provider API date limits still
   apply. The worker verifies pending payments at the configured interval and revisits terminal
   records hourly to detect reversals/fee updates. Webhooks bring the next verification forward.

3. **Customer flow and API contract**

   Both wallet writes still require `Idempotency-Key`. In Paystack mode, deposit/withdrawal
   creation returns HTTP **202**, not confirmation of payment. The accepted response includes
   `payment_id`, `payment_status`, the wallet transaction reference, and any reserved amount.
   Replaying the same key returns that original acceptance response; fetch the current state
   using `GET /api/payments/{payment_id}`. Only the authenticated owner can read it. The recent
   owner list is `GET /api/payments`.

   For a deposit, the worker initializes checkout with a reference already committed in the
   database. The UI polls for the checkout URL and sends the customer to Paystack's hosted page.
   Card data never passes through this application. No wallet credit occurs until a server-side
   verification matches the stored reference, NGN amount in integer kobo, and test/live mode.

   For a withdrawal, the UI loads `/api/payments/banks` and confirms the account through
   `POST /api/payments/beneficiaries` with `account_number` and `bank_code`. The application
   resolves the account name and creates a Paystack recipient. The user sees the confirmed name
   and submits `beneficiary_id`, `amount`, and `pin` to `/api/wallet/withdraw`. Raw bank-detail
   overrides and someone else's beneficiary cannot be used on the real-provider path. Full bank
   account numbers are not stored; persisted records contain provider tokens, a keyed fingerprint,
   bank code, and last four digits.

   Withdrawal creation reserves principal plus the snapshotted platform fee. The public balance
   response distinguishes `wallet_balance` (available), `reserved_balance`, and `ledger_balance`.
   Transfers, other withdrawals, and ledger debits cannot spend the hold. Verified completion
   releases the reservation and posts the principal/fee/incentive entries in one transaction.
   Verified failure releases the hold without customer ledger postings. HTTP 200 from transfer
   initiation is not considered completion. Paystack transfer-approval/OTP states stay pending
   with an operator notice; this integration never disables Paystack approval or collects its OTP.

   Pending payment identifiers and retry keys survive a reload in the same browser tab. A terminal
   status clears the local pending key, allowing a new intentional request. Closing the tab or
   clearing browser storage can remove that state; the server intent and history remain durable.
   Payment history links to current status and shows incoming transfers/withdrawal reversals with
   the correct direction.

4. **Crash recovery and webhook handling**

   - The accepted intent, original idempotency response, and reservation commit before provider
     network I/O. Customer account locks are never held during Paystack requests.
   - Workers claim due rows with `SKIP LOCKED`, persist a lease/token, and commit before network
     I/O. Expired leases are reclaimable. Every state/ledger update checks the token, so an old
     worker cannot overwrite the result after another worker takes over.
   - A worker verifies the stored provider reference before retrying. If Paystack reports it
     missing, a nonterminal payout can be submitted again **with the same reference**. Timeout,
     API error, or an unknown outcome never creates a fresh reference or releases a payout hold.
   - A successful provider payout followed by a process/database crash is recovered by verifying
     that same reference and posting the ledger once. The local intent row serializes webhook,
     polling, operator retry, and settlement-driven recovery.
   - Webhooks are checked against the raw bytes. The timestamped signature enforces the provider's
     five-minute clock tolerance and supports multiple signatures during rotation. Legacy mode
     is accepted only when no newer signing secret is configured. Events are durably deduplicated
     before acknowledgment and only schedule verification; their amount/status is never trusted
     as a posting instruction. Unknown references create notices, not wallet credit.
   - A lost checkout-initialization response may leave an existing unpaid provider transaction
     whose checkout URL cannot be recovered through verification. The reference remains monitored
     and any later verified payment is credited once. The UI exposes the missing-link case and
     permits a new intentional deposit; it does not fabricate a checkout URL or credit funds.
     Support can investigate the retained reference in Paystack. Payout uncertainty always keeps
     the hold; there is no force-success or force-release endpoint.

5. **Reversals, fees, and accounting policy**

   Reversals append compensating transactions; original ledger entries remain intact. A payout
   reversed after completion refunds principal and platform fee, recovering the original reward,
   coverage contribution, and revenue up to their available balances. Any spent incentive or
   unavailable revenue is recognized as a platform payment expense and reported for review.
   This prevents a reversal from creating negative customer reward/coverage balances.

   A reversed deposit recovers only the customer's unreserved available funds. Any shortfall is
   booked as a platform expense and marked for recovery review; the account is frozen.
   This entry recognizes the loss; it is not a debt-collection or write-off decision. Disputes and
   contradictory terminal outcomes are separately flagged. Manual recovery/customer decisions
   remain the operator's responsibility; do not unfreeze an account merely to hide a discrepancy.

   Verified provider processing fees are separate ledger expense transactions, including later fee
   adjustments. Provider expenses and bank cash are explicit debit-normal accounts; their negative
   signed balances follow this project's existing clearing-account convention. Customer balances,
   revenue, and incentive pools retain nonnegative constraints. Platform revenue on the older
   overview is fee revenue before these provider costs; inspect settlement/expense records when
   evaluating net results.

6. **Settlement reconciliation and operations**

   The worker periodically fetches every page of Paystack settlement headers and their transaction
   pages. Each known deposit is matched to its local intent, amount, mode, currency, recorded credit,
   provider fees, and current verified outcome. Missing callback postings can therefore be recovered
   without issuing value twice. Gross/fee/net totals are checked; unknown payments, duplicate items,
   unsupported deductions, or mismatches produce `needs_review` reports. Incomplete page fetches
   fail the run and do not advance the successful scan boundary. Local ledger and reservation
   totals are also audited.

   Automatic scans resume from the latest completed interval with a three-day overlap. The first
   scan starts before the earliest local payment (or seven days ago when none exist). Use explicit
   backfills for older merchant activity or a settlement that changes outside the overlap. This
   reconciles the selected Paystack reporting window; it is not a proof that unrelated merchant
   transactions or every external bank statement have been imported.

   `/admin/payments` provides current payments, safe verification retries, reconciliation runs,
   notices, and settlement reports. Matching a provider settlement **does not assert a bank receipt**.
   After independently checking the bank statement, an admin may record the exact net amount and
   a unique statement reference. That creates a single transfer from provider clearing to the bank
   cash account. Repeated confirmation returns the existing transaction; a receipt cannot be
   assigned to two settlements. There is no bank-feed connector in this project, so bank matching
   is deliberately manual. Adjusted/unclear settlements cannot be confirmed as matched receipts.

   Useful endpoints are `GET /api/admin/payments`, `POST /api/admin/payments/{id}/retry`,
   `GET/POST /api/admin/reconciliation/runs`, `GET /api/admin/reconciliation/issues`,
   `GET /api/admin/settlements`, and `POST /api/admin/settlements/{id}/bank-receipt`.
   A queued/running job with no progress, a repeatedly failing verification, a long-lived hold,
   any ledger/reservation discrepancy, or a `needs_review` settlement requires operational review.
   These durable records do not send email/SMS/pager alerts; connect deployment monitoring to them
   before a supported pilot.

   **Blocked withdrawals and cancellation:** an exact Paystack Starter Business
   rejection moves the intent to `blocked` with `provider_payouts_not_enabled`.
   Automatic verification continues, but the worker does not resubmit a blocked
   intent. A generic HTTP error, timeout, or missing reference alone cannot release
   funds. Each submission is marked uncertain before network I/O; a rejection does
   not erase uncertainty from an earlier attempt.

   An admin can use **Cancel blocked withdrawal** with an audit reason, or
   `POST /api/admin/payments/{id}/cancel` with `{"reason":"Provider approval pending"}`.
   This queues `cancel_requested`; it does not immediately change available funds.
   Only a known rejection with no uncertain prior submission is eligible. The worker
   takes a fenced lease, performs a fresh explicit reference-not-found verification,
   locks and checks the original transaction/wallet/reservations, then releases the
   principal plus fee once and marks the intent `cancelled`. No journal credit is
   invented because no withdrawal debit occurred. Repeated cancellation is idempotent;
   retry cannot revive a cancelled withdrawal. Create a new request after approval.

   If the provider reports an existing transfer, its verified outcome takes precedence:
   pending transfers retain their holds and confirmed success is posted normally.
   Verification failure retains the hold and retries verification. An unexpected active transfer
   after cancellation freezes the account for review without silently debiting it.
   Legacy attempts need independent reconciliation of every prior submission before
   they can be classified as safe; the public API has no override for uncertain holds.

7. **Verification and activation**

   Run backend tests with `TEST_DATABASE_URL` pointing at a disposable PostgreSQL database:

   ```bash
   python -m pytest tests/ -q
   ```

   Provider tests use `httpx.MockTransport`; lifecycle tests simulate a remote ledger that survives
   local worker restarts. Tests cover payout acceptance timeouts, crashes before local commit,
   lease takeover/fencing, duplicate events/requests, amount/currency/mode/recipient mismatch,
   held-fund protection, reversals after spending, provider costs, settlement discrepancies,
   manual bank receipts, and upgrade from the old enum/schema. Frontend retry tests run with
   `npm test`; production compilation runs with `npm run build`.

   The sandbox deposit and empty-report reconciliation passed on 2026-12-31; withdrawals were
   rejected because the integration is a Starter Business. Enable Transfers through Paystack's
   business approval process before completing that check. See [the results](review/PAYSTACK_E2E.md)
   for the safely cancelled test withdrawal and exact limits of the run. Before live use,
   complete the remaining Paystack **test-mode** end-to-end checks, persistent HTTPS webhook delivery,
   hosted checkout, and the account's transfer-approval flow. Confirm each expected ledger and
   settlement result. Then use a separate production database/environment and live credentials.
   Live mode requires production settings, HTTPS callback, debug off, a private signing key, and
   verified live funding only. Backend and worker reject a database with mock/test-funded wallets
   or ledger drift; changing a key does not convert test money into live money.

   Worker availability, database backups, provider account readiness, monitoring, and customer
   support remain launch dependencies. Nothing is deployed or activated by adding this code.

Provider contracts checked against [transactions](https://paystack.com/docs/api/transaction/),
[single transfers](https://paystack.com/docs/transfers/single-transfers/),
[webhooks](https://paystack.com/docs/payments/webhooks/), and
[settlements](https://paystack.com/docs/api/settlement/).
