# Paystack test webhook verification

Run date: 2026-12-31. Result: test endpoint configured and real signed delivery,
provider resend deduplication, invalid-signature rejection, and controlled
out-of-order notifications passed. No live payment or live endpoint was used.

## Configuration

- Dedicated Paystack test endpoint: `WHK_df0863df`, named
  `ZionhiltPay local sandbox webhooks`, enabled.
- Subscribed events: `charge.success`, `transfer.success`, `transfer.failed`,
  `transfer.reversed`. Existing provider endpoints were not modified.
- Temporary URL:
  `https://motherboard-elizabeth-internationally-sends.trycloudflare.com/api/payments/webhooks/paystack`
- The user saved the existing Test Mode signing secret in ignored `backend/.env`.
  No secret was rotated, generated, or printed.
- Cloudflare Quick Tunnel (cloudflared 2026.12.2) forwards to the test-only relay
  on loopback port 8765. The relay forwards only the exact signed webhook POST
  to the local API on port 8000. It preserves raw bytes and signature headers,
  limits bodies to 1 MiB, has a bounded upstream timeout, and fails closed.
- Public requests to `/docs`, `/api/health`, and `/api/wallet/balance` returned
  404. Unsigned webhook POST returned 401. The tunnel does not expose the API's
  authentication, wallet, or admin routes.

## Actual external-provider observations

1. Paystack's endpoint ping returned `data.ok=true`; an authenticated `ping`
   event was persisted in the local test database. This integration's current
   ping response contains only `ok`, unlike the documentation's expanded sample.
2. A separate regular synthetic customer, `zionhiltpay-webhook-e2e@example.com`,
   started at zero balance and completed a NGN 100 hosted checkout using the
   visible TEST Success option. No mock funding was inserted. The original test
   customer's NGN 1,000 wallet and cancelled withdrawal were preserved.
3. Paystack recorded `charge.success` as **Delivered, HTTP 200** for resource
   `6914192020`, event `6b36421a851fa41c49138466`, endpoint `WHK_df0863df`.
4. Before the worker ran, the payment still awaited verification, with one event,
   zero journal entries, and zero wallet balance. This proves webhook delivery
   itself did not authorize credit. The worker then verified Paystack and posted
   NGN 100 once, with two original deposit journal entries.
5. The exact genuine provider event was resent successfully. A further checked
   resend advanced Paystack's delivery timestamp from
   `2026-12-31T11:54:39.000Z` to `2026-12-31T11:55:51.000Z`, with HTTP 200.
   Local event count, two deposit journal entries, succeeded status and NGN 100
   balance were unchanged after another worker verification.

The resend API for this integration required
`{"events":[{"id":"<event-id>","webhook_url_code":"<endpoint-code>"}]}`.
The documented `ids` payload and an array of bare IDs were rejected with HTTP
400 before any resend; the explicit validation responses identified the required
fields. No broad event resend was used.

## Controlled signed HTTP tests through the public endpoint

These notifications were signed locally with the configured test signing secret;
they are test fixtures, distinct from genuine Paystack-originated deliveries.

| Check | Observed result |
| --- | --- |
| Missing signature | HTTP 401 |
| Wrong signing secret | HTTP 401 |
| Raw body changed after signing | HTTP 401 |
| Timestamp older than tolerance | HTTP 401 |
| Timestamp too far in the future | HTTP 401 |
| Legacy API-key signature while signing secret configured | HTTP 401 |
| Three identical bodies signed with fresh timestamps | Three HTTP 200 responses; one persisted event |
| Failure, success, repeated failure notification order | Succeeded payment, NGN 100 balance and two original journal entries preserved after each provider verification |
| Old success notification for cancelled withdrawal | Remained cancelled; no resubmission; original wallet NGN 1,000 available and NGN 0 reserved |

No notification amount/status was trusted as a ledger instruction. The controlled
deposit notifications deliberately used a wrong amount and stale status; the
worker used authoritative provider verification instead. The final deposit had
four distinct stored notifications: one genuine charge event, one controlled
duplicate body, and two distinct controlled out-of-order bodies. Resends of
identical bodies did not add rows.

Final checks found zero ledger drift and zero reservation drift. The separate
webhook-test wallet contains NGN 100 test funds and no reservation.

## Regression checks and operation

All 28 focused signature, webhook, ordering and relay tests passed against isolated
PostgreSQL test schemas. Coverage includes raw byte preservation, timestamp
validation, duplicate timestamp rejection, re-signed duplicate events, both event
orders, provider reversal notifications, cancelled withdrawals, body limits, and
relay route isolation. Existing test fixtures explicitly reset the signing secret
so local credential configuration cannot change their behavior.

The endpoint is enabled and the local API, relay, tunnel and payment worker were left running for
continued testing. The Quick Tunnel URL works only while those processes and the
test database are running. Restarting the tunnel gives a new URL: update this
dedicated endpoint and ping it again. Pause this test endpoint when retiring the
relay; a stable HTTPS deployment is needed for persistent staging/production use.
The independent payment worker processes queued verifications. The assertions
above used fresh one-shot worker processes; the continuous test worker was
started after those checks for ongoing webhook operation.

References:
- [Paystack webhook verification and ordering guidance](https://paystack.com/docs/payments/webhooks/)
- [Paystack webhook endpoints](https://paystack.com/docs/api/webhook-endpoints/)
- [Paystack event inspection and resends](https://paystack.com/docs/api/webhook-events/)
- [Cloudflare Quick Tunnels](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/)
