# New onboarding account: hosted deposit and reconciliation

Verified 2026-12-31 against the existing free staging service and Neon database.
Application commit: `53e89fcd7b639f810c2f6b2f2ec383858e121c50`.
The account is the newly registered, email-verified onboarding test customer.
Generated credentials remain in ignored local state and are not in this report.

## Results

| Check | Observed result |
| --- | --- |
| Authenticated payment configuration | Paystack / test / NGN |
| Initial wallet / ledger / reservation | NGN 0 / 0 / 0 |
| Deposit initialization | NGN 100; HTTP 202 |
| Identical idempotency-key replay | Original payment returned; replay header true |
| Same key with NGN 101 | HTTP 409; no second payment |
| Paystack hosted checkout | Explicit TEST banner; Success test option; NGN 100 |
| Independent Paystack verify API | domain test, status success, NGN 100, fee NGN 1.50 |
| Persisted payment | succeeded; underlying transaction completed |
| Wallet / ledger / reservation after payment | NGN 100 / 100 / 0 |
| New customer's payment count | 1 |
| Deposit journal | 2 entries; debit-minus-credit difference NGN 0 |
| Stored charge.success events for payment | 1 |
| Settlement reconciliation job | completed; report_count 0; last_error NULL |
| Original deposit replay after reconciliation | Same payment; wallet stays NGN 100 |
| Deployment-window error/critical logs | No entries |

Provider reference: `zhp-5dcb543764d24644b83faa154ebff348`.
Reconciliation run: `b48f974e-1362-4bdb-9fb6-9dcaebdfc970`.

The deposit used the normal authenticated API, genuine hosted Paystack sandbox
checkout, signed webhook delivery, and the hosted payment worker. The provider's
read-only transaction verification independently matched the stored amount,
status, mode, currency, and fee. Neon was inspected through its signed-in SQL
console; no database credentials were revealed.

The reconciliation job was queued directly in the staging durable job table
through the Neon SQL console, restricted to test mode and the succeeded deposit.
The existing hosted worker completed it. This did not exercise the admin
reconciliation API or grant the customer admin permissions. No balances or
payment outcomes were manually changed.

## What remains unverified

Paystack returned **no settlement reports** for this test window. The completed
run verifies provider settlement polling and the application's ledger/reservation
consistency checks. It does not demonstrate positive settlement-item matching,
a bank payout, or a bank-statement receipt. No artificial bank receipt was
recorded. Provider settlement data will be needed for those checks.

The subsequent isolated synthetic fixtures cover positive matching and receipt
posting, as recorded in `SYNTHETIC_SETTLEMENT_VERIFICATION.md`. They do not change
the genuine-provider and bank-evidence limits above.

The free Render service's worker still pauses when the web service sleeps.
No live keys, live transactions, withdrawals, account permission changes,
deployment changes, or paid resources were used in this test.
