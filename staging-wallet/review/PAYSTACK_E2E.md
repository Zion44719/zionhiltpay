# Paystack test-mode end-to-end run

Run date: 2026-12-31. Status: deposit and empty-report reconciliation passed
against the Paystack test API; successful withdrawal is blocked by the account's
Starter Business restriction. This was a sandbox run; no live money was moved.

## Prepared environment

- Backend local `.env`: Paystack provider, test mode, localhost callback; webhook
  configuration deferred at the user's request. Credential values are excluded
  from this report and source control.
- Dedicated local PostgreSQL database `zionhiltpay_paystack_test` on loopback port
  55432, owned by a non-superuser application role, initialized from `db/schema.sql`.
- Synthetic test customer/admin with zero starting balance. Test credentials are
  kept only in ignored local storage. No simulated funds were inserted.
- Signed-in Paystack dashboard confirmed Test Mode. It reports no legacy secret
  key and directs the integration to restricted keys.
- Adapter accepts mode-matched backend `sk_` and `rk_` credentials. Public,
  wrong-mode, and empty credentials are rejected before provider requests.
- Restricted credentials cannot authenticate legacy webhook signatures. Polling
  can run without a webhook; signed webhooks require a signing secret.

## Observed results

| Check | Result |
| --- | --- |
| API authentication | Balance and banks calls authenticated with the local test credential. |
| Deposit creation | HTTP 202; committed intent and zero wallet credit before worker/checkout. |
| Hosted checkout | Paystack displayed TEST and NGN 1,000; selected the built-in Success option and completed checkout. |
| Deposit verification | Fresh worker process verified success and posted one NGN 1,000 wallet credit. |
| Provider processing cost | NGN 15 booked separately; customer wallet received the full NGN 1,000. |
| Deposit replay/reprocessing | Same request key returned HTTP 202 with Idempotency-Replayed=true; another fresh worker verification kept the original two deposit journal entries and NGN 1,000 ledger balance. |
| Bank beneficiary | Paystack confirmed its documented Zenith test account (last four 0001, bank 057). |
| Withdrawal creation | HTTP 202 for NGN 100 plus NGN 25 fee; NGN 125 reserved before network submission. |
| Withdrawal submission | Paystack returned HTTP 400: "You cannot initiate third party payouts as a starter business". Two same-reference submissions were rejected; verification between attempts returned Transfer not found. |
| Withdrawal replay | Same request key returned original acceptance; exactly one withdrawal intent and one NGN 125 reservation. No withdrawal journal entries or successful transfer were observed. |
| Reconciliation | Completed run with zero settlement reports; zero ledger drift and zero reservation drift. |

Before the cancellation follow-up: NGN 1,000 ledger, NGN 125 reserved, NGN 875
available; reward and insurance balances both zero. The hold was pending with
`provider_http_400` recorded. It has now been released as documented below. There is
no continuously running worker in this test; work was processed in separate
one-shot processes. No fabricated transfer success or bank receipt was recorded.

Deposit payment ID: `64e46744-a5e0-42ff-bfec-8b1860fdd51d`.
Withdrawal payment ID: `98a1cd53-8a0e-4bbb-b834-ceb61db66627`.
Reconciliation run ID: `25ad3584-9be1-420a-a2b7-d35a504bd329`.

## Defect fixed and regression verification

The real API returns `Transaction reference not found.` with a trailing period.
The adapter previously matched the unpunctuated form only, leaving a new deposit
queued with `provider_http_400`. It now strips surrounding whitespace and one
terminal period before matching the existing exact missing-reference messages.
Unrelated errors remain ambiguous; funds are not released on them.

The combined adapter and payment-recovery suite passed all 68 tests after this
fix (107 seconds); the focused adapter suite also passed all 31 tests. The previous
full backend run passed all 152 tests against isolated PostgreSQL schemas. Automated
provider tests use controlled responses; they are distinct from this sandbox run.

## Blocked-withdrawal remediation and actual hold release

The user authorized cancelling the rejected withdrawal and releasing NGN 125.
Migration 003 was applied to the isolated test database. It conservatively marks
legacy attempts uncertain; it does not infer a safe rejection from generic HTTP 400.

For this exact historic test reference, both submission responses were directly
observed as the documented Starter Business rejection, with no accepted attempt.
A one-off review verified the exact mode/reference/amount/fee/two-attempt history,
zero withdrawal journal entries, and a fresh explicit Paystack Transfer not found
response. It recorded `LEGACY_PAYOUT_REJECTION_RECONCILED` with the evidence before
classifying this specific row as blocked and safe to cancel. This was an audited
review of known evidence, not an override exposed by the cancellation API.

The normal admin API then queued cancellation, keeping NGN 125 reserved. A fresh
worker performed another Paystack reference check (HTTP 404, Transfer not found),
locked the intent, original transaction and wallet, checked reservation consistency,
and released the hold once. Payment status is `cancelled`; the original transaction
is `failed` with cancellation metadata. No withdrawal debit or artificial refund
journal was posted.

**Verified final balances: NGN 1,000 available and ledger balance; NGN 0 reserved;
reward and insurance both NGN 0.** Repeated cancellation returned `cancelled`,
retry returned HTTP 409, a fresh worker did not submit a transfer, and the audit
trail contains exactly one `WITHDRAWAL_CANCELLED_HOLD_RELEASED` event.

Post-release reconciliation run `202779b6-7137-4594-ba91-efee9889a21e` completed
with zero reports, zero ledger drift and zero reservation drift.

The code now gives exact payout restrictions a durable `blocked` state, preserves
prior submission uncertainty, and supports admin cancellation with a reason. Fresh
provider absence plus durable rejection evidence is required before release.
Timeouts retain holds; cancelled payments cannot be resubmitted. Unexpected active
provider transfers after cancellation freeze the customer account for review.

Validation: 84 adapter/recovery/migration tests passed, followed by the additional
competing-cancellation-worker regression and all 10 focused cancellation/blocking
cases after the final late-transfer guard. All 7 frontend tests and the frontend
production build passed. No frontend tests alone establish bank/provider behavior.

## Remaining release checks

Paystack must enable Transfers for this integration (Registered Business
eligibility/account approval) before successful withdrawal can be tested. After
that, create a new intentional withdrawal and verify principal, fee, reservation
release, provider status, and replay behavior. The original request is cancelled
and cannot be revived. Blocked-state handling and verified cancellation are now
implemented; successful payout testing is still pending provider approval.

The run prepared an injection to discard an accepted transfer response, but
Paystack rejected submission before acceptance, so that injection did not fire.
Accepted-transfer response loss, process death after remote acceptance, lease
takeover, and successful withdrawal recovery therefore remain covered only by
the automated lifecycle tests, not this external-provider run. The deposit did
recover across separate worker processes and re-verification without duplicates.

Webhooks were initially deferred, then configured and tested in the subsequent
[webhook run](PAYSTACK_WEBHOOK_TEST.md). Genuine signed delivery and exact-event
resends passed, as did controlled out-of-order notifications. Persistent hosting,
actual provider failure/reversal, and live bank receipt matching remain separate
release checks.

Paystack does not process settlements in test mode. An empty settlement response
can validate API connectivity and empty-report handling, but cannot establish a
matched bank payout. Actual bank receipt confirmation requires real statement
evidence and is outside this sandbox run.

References:
- https://paystack.com/docs/developer-tools/api-keys/
- https://paystack.com/docs/api/authentication/
- https://paystack.com/docs/payments/test-payments/
- https://support.paystack.com/en/articles/2128898
