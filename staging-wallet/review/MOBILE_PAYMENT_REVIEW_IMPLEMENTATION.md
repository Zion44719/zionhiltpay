# Menu and payment review implementation

Implemented on `feat/mobile-payment-review`, based on main `c521e58e36bbd8aa43f7356d991308302fbf8d39`. No staging deployment, remote push, credentials, or Paystack mode changes were performed for this feature.

## Delivered behavior

- Mobile and tablet hamburger navigation, active links, Escape dismissal, focus return, route-change dismissal, logout, and role-aware Admin visibility. Desktop navigation remains available at wide viewports.
- Transfer and withdrawal: Details → Review → PIN → receipt or pending payment status. Deposit: Details → Review → provider payment status. Review shows resolved recipient or confirmed bank holder, amount, fee, and total. Deposits separately disclose that provider charges appear at checkout.
- Back from PIN returns to Review and clears the PIN. Back/Edit preserves draft details and requires another server review. Browser Back follows the same step history. Drafts and PINs are not persisted.
- Bank lookup inputs are frozen while confirming. Editing either bank field invalidates the beneficiary; late responses are ignored after edits, newer requests, or unmount. Returned bank code and account suffix must match the requested details.
- Two-minute server quotes bind the actor, payment details, resolved destination, fees, and expiry. Submission checks current fees and destination. An expired or changed quote requires review again. Quotes cannot authenticate a user and do not replace PIN or ledger checks.
- Duplicate submission is blocked. Unknown outcomes lock editing and permit retrying the same intent or checking History. Existing idempotency keys survive re-quoting and expired-quote replay. A completed payment remains replayable after its quote expires.
- Pending status and receipts show actual fees and totals. Leaving a pending payment does not cancel it; History can reopen its status.

## Verification

- Full backend regression run: **274 passed** with the first six new quote cases included.
- Final focused quote integration run after adding two authorization cases: **8 passed**. These cover fee consistency, expiry, fee changes, altered recipients, actor/type binding, confirmed beneficiary ownership/mode, PIN enforcement, deposit posting, and completed idempotent replay.
- Frontend regression run: **14 passed**; production build succeeded.
- Local browser checks at 390, 768, and 1280 CSS pixels: menu behavior and permissions, no horizontal overflow, preserved draft edits, PIN clearing, browser Back, server totals, bank edit invalidation, queued withdrawal, and History resumption.
- A synthetic transfer deliberately returned HTTP 503 after committing. Retry recovered the same transaction. Read-only database audit found **one** transfer for that intent, sender balance **₦891.39**, recipient credit **₦107**, withdrawal reservation **₦125**, available balance **₦766.39**, and **zero unbalanced journals**.
- Local browser preview uses the real application with an isolated disposable PostgreSQL schema and a fake Paystack adapter. It makes no external payments. These results do not establish real bank receipt or settlement.

## Deployment and compatibility

- Deploy the backend and rebuilt frontend together: the new UI needs `POST /api/wallet/quote`.
- No database migration or new environment keys are required.
- Quote tokens are optional for compatibility with existing API clients; the new UI always supplies one. Financial authorization, idempotency, and ledger controls remain server-enforced. Making quotes mandatory for every API client is a separate versioning decision.
- Preserve `PAYMENT_PROVIDER=paystack`, `PAYSTACK_MODE=test`, and existing staging test credentials. This feature has not yet been deployed to staging.
- This implements the requested navigation and review scope. It does not resolve the previously documented live payout approval, always-on hosting, KYC verification, tier-limit enforcement, or real settlement evidence gaps.

Local preview: <http://127.0.0.1:8012>. Synthetic customer: `mobile@example.com`, password `PreviewPass123!`, transaction PIN `5294`. These are disposable preview credentials only.
