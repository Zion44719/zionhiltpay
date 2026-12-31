# Historical JWT key audit and scoped rotation

Completed 2026-12-31 without revealing signing keys, tokens, or connection URLs.

## Scope and findings

One distinct JWT signing key was found in the repository's historical
`backend/.env`. The current Git source and source ZIP exclude that file.

Normal authenticated logins were performed against:

- The Render staging API, using the newly verified onboarding test account.
- The existing local API on port 8000, using its sandbox test customer.
- The isolated local preview on port 8011, using its synthetic preview customer.

The issued HS256 tokens were checked locally with the established JOSE library
against the known historical key. **None used the exposed key.** No tokens were
fabricated, altered, or submitted to bypass authentication. Current Render secret
values were not revealed or copied to conduct the check.

The active reviewed local backend's `.env` already had a different key. The only
remaining matching configuration was the ignored, inactive legacy copy at
`.cache/staging-checkout/backend/.env`.

## Rotation and verification

That inactive legacy copy now has a new independently generated 64-byte random
secret encoded as URL-safe text. Only `JWT_SECRET_KEY` changed; all other parsed
configuration values were compared before/after and remained identical. The file
is ignored and untracked. The new value is not in Git, reports, or the source ZIP.

Refresh and profile checks passed against all three active applications. Their
issued tokens do not validate with the exposed key. Paystack configuration stayed
in **test** mode on all three applications. Staging readiness and identity-storage
availability passed, and its customer wallet remained NGN 100 with NGN 0 reserved.

No active application used the compromised key, so no active signing key,
session invalidation, process restart, or Render redeployment was necessary.
Temporary audit token state was removed after verification.

## Boundaries and related finding

This is an audit of the identified application configurations and running
endpoints, not a guarantee about copies or deployments outside this workspace
and the connected Render project. Git history was not rewritten; the retired
JWT value remains historically visible and must never be reused.

The legacy environment also contains separate identity-encryption configuration.
Staging's identity key is independently generated and differs from that legacy
key. Identity keys were preserved during JWT rotation to avoid making old data
unreadable. The follow-up identity-key audit and migration are now complete:
one legacy local ID was safely re-encrypted with its derived fingerprint. See
`IDENTITY_KEY_ROTATION.md` for verification and recovery details.
