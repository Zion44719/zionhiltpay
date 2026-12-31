# Synthetic settlement matching and bank receipt verification

## Scope

Exercises the application settlement reconciler, payment worker, admin HTTP API,
and PostgreSQL ledger with a fake provider transport. Every fixture sets Paystack
mode to `test` and uses a dummy test key. No requests go to Paystack or a bank.
The existing Render service, Neon staging database, and funded staging customer
are not modified by these fixtures.

The PostgreSQL test harness creates a unique disposable schema on the local test
database. Synthetic user/admin permissions and funds exist only in that schema.
The provider fixture supplies successful transactions without webhook callbacks,
so settlement processing must recover the missing credits through the normal
payment verification/posting path.

## Positive fixture

| Component | Amount |
| --- | ---: |
| Payment A | NGN 100.00 |
| Payment B | NGN 50.00 |
| Gross settlement | NGN 150.00 |
| Provider fees | NGN 2.25 |
| Expected bank receipt | NGN 147.75 |

The tests queue reconciliation through the admin API and invoke the real worker
with the synthetic provider. Expected result: one matched settlement, two matched
items, no discrepancies, and two recovered customer credits. The admin receipt
endpoint must post exactly the net amount between external clearing and the bank
asset account. Customer wallet value is unchanged by recording the bank receipt.

The ledger stores credits minus debits for every account. A bank asset receipt
is a debit, so its stored signed balance is negative; assertions normalize that
to the positive receipt total and also verify both journal legs and consistency.

## Cases

- Successful matching and exact-net receipt posting, with an audited admin ID and
  settlement ID in transaction metadata.
- Repeated reconciliation and receipt replay without a second bank transaction.
- Four concurrent identical receipt requests returning the same transaction.
- Wrong net, zero/negative, fractional, string, and boolean receipt amounts.
- Non-admin confirmation rejected.
- Changed amount or reference on an already recorded receipt rejected.
- One bank reference cannot fund two distinct settlements; rejected writes roll
  back, and a separate valid reference can subsequently succeed.
- Pending settlement, incorrect totals, deductions, duplicate items, unknown
  payment, fee mismatch, and item-currency mismatch cannot authorize a receipt.
- Live-mode or wrong-currency headers fail durably while app mode stays `test`.
- A changed settlement net after receipt requires review without altering the
  recorded bank transaction; an older observation cannot overwrite newer data.
- Ledger or reservation drift prevents receipt posting.

## Result

**32 passed, 52 deselected** in 120.11 seconds: 25 new synthetic scenarios plus
7 existing settlement/receipt/reconciliation regressions. There were no failures.
Existing Starlette/python-jose deprecation warnings remain. No application code
changes were needed; the new tests and this report are retained for regression
coverage. The staging service configuration and Paystack test mode are unchanged.

## Reproduction

With dependencies installed and `TEST_DATABASE_URL` pointing to a disposable local
PostgreSQL database, run from `backend/`:

```sh
pytest tests/test_settlement_sandbox.py tests/test_payment_recovery.py -k "settlement or receipt or reconciliation" -q
```

## Limit

These are synthetic application integration tests, not provider settlement reports
or bank-statement evidence. The bank receipt endpoint validates an authorized
operator's supplied amount/reference against a matched settlement; it does not
independently authenticate a bank statement or call a bank feed. Genuine provider
settlement matching and actual bank-receipt evidence remain to be tested when
those records are available. No synthetic receipt is inserted into Neon staging.
