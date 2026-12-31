# Legacy identity-key audit and rotation

Completed without displaying plaintext IDs, keys, ciphertext, or fingerprints.
The historical key was found in one inactive legacy local environment and still
encrypted one ID in its associated local database.

## Migration result

- One legacy encrypted ID was readable before migration and remains readable.
- Generated a new independent Fernet key; no JWT or provider key was reused.
- Re-encrypted the ID and recomputed the legacy duplicate-ID fingerprint in one
  locked database transaction. The legacy fingerprint depends on the encryption
  key, so replacing the env variable alone would have broken duplicate lookup.
- Switched the ignored legacy `.env` to the new key and verified it with the
  legacy application's actual decrypt/encrypt/fingerprint helpers.
- Plaintext equality, last-four masking, and duplicate-ID lookup were preserved.
  The exposed key no longer decrypts the active ciphertext.
- User security, KYC, consent, other metadata, and all account/transaction/ledger
  data remained unchanged. The database's normal `updated_at` trigger advanced
  the migrated user's timestamp; that expected change was explicitly allowed.

The initial strict check detected that trigger and rolled back before the config
switch. Original ciphertext and config were confirmed intact, then a
trigger-aware plan was verified and applied. No trigger was disabled.

## Recovery and tests

An encrypted recovery plan holds the original and replacement ciphertext and
fingerprints, with enough key material for deliberate recovery. It is wrapped
with a separate recovery key. The original encrypted plan is also retained.

The owner-only recovery directory and its key are outside Git/ZIPs. A durable
copy is at `private-recovery/legacy-identity-rotation/`, outside `.cache/`, and is
explicitly ignored by the workspace Git configuration. Keep that directory and
the active legacy `.env` securely backed up. Do not share the recovery key or
decrypt the plan into logs or chat.

Synthetic local-schema tests covered migration with an update trigger, unreadable
source rollback, crash after DB commit but before env switch, repeated apply,
rollback, and reapply. All passed. Recovery remains available after migration;
the historical key is retained only inside encrypted recovery material/Git
history, not in active identity configuration.

## Other environments

- Neon staging: one encrypted ID audited from a private ciphertext export. It
  decrypts with the independent staging key, matches its fingerprint and masked
  suffix, and does not decrypt with the historical legacy key.
- The temporary export was wrapped into protected recovery storage and its
  Downloads copy removed. The console was returned to an aggregate-count query.
- Reviewed local API database: no encrypted-ID columns/data to migrate.
- Disposable preview: its synthetic ID does not use the legacy key; its process
  and independent ephemeral key were left untouched.
- Staging login, masked identity profile, database/worker readiness, and identity
  storage availability passed after migration. Paystack remains test.

No Render keys, staging records, live payments, identity verification status, or
customer balances were changed. Only the affected legacy local ID/configuration
needed rotation. No staging redeploy was necessary.

## Limits

This audit covers the identified workspace configurations, associated local DBs,
and the connected Neon staging DB. Unknown external copies/backups/deployments
were not audited. Key rotation cannot undo exposure of older ciphertext copies
paired with the historical key; Git history was not rewritten.
