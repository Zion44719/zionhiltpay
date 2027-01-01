// Keep the same key after network/5xx/429 failures, including page reloads.
// Store only a payment fingerprint and random key; never store the PIN/details.
const inFlight = new WeakMap()

export async function postPayment(client, operation, payload, {
  userId, storage = globalThis.sessionStorage, crypto = globalThis.crypto,
} = {}) {
  if (!userId) throw new Error('Log in before making a payment.')
  const intent = Object.fromEntries(Object.entries(payload).filter(([key]) => !['pin', 'quote_token'].includes(key)).sort())
  intent.amount = Number(payload.amount).toFixed(2)
  const flightKey = JSON.stringify([userId, operation, intent])
  const active = inFlight.get(client) || new Map()
  inFlight.set(client, active)
  if (active.has(flightKey)) return active.get(flightKey)
  const pending = send()
  active.set(flightKey, pending)
  try { return await pending } finally { active.delete(flightKey) }

  async function send() {
    const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(intent)))
    const fingerprint = Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, '0')).join('')
    const slot = `zhp_payment:${userId}:${operation}:${fingerprint}`
    const key = storage.getItem(slot) || crypto.randomUUID()
    // Fail before sending if storage is unavailable; a transient key would lose
    // retry protection when the customer reloads after an unknown outcome.
    storage.setItem(slot, key)
    try {
      const response = await client.post(`/api/wallet/${operation}`, payload, {
        headers: { 'Idempotency-Key': key },
      })
      if (response.status === 202 && response.data?.payment_id) {
        storage.setItem(`zhp_pending_payment:${userId}:${operation}`, JSON.stringify({ data: response.data, slot }))
      } else {
        storage.removeItem(slot)
      }
      return response
    } catch (error) {
      const status = error?.response?.status
      if (status >= 400 && status < 500 && ![401, 409, 429].includes(status)) {
        storage.removeItem(slot)
      }
      throw error
    }
  }
}

export function pendingPayment(operation, userId, storage = globalThis.sessionStorage) {
  try { return JSON.parse(storage.getItem(`zhp_pending_payment:${userId}:${operation}`) || 'null') } catch { return null }
}

export function clearPendingPayment(operation, userId, storage = globalThis.sessionStorage) {
  const pending = pendingPayment(operation, userId, storage)
  if (pending?.slot) storage.removeItem(pending.slot)
  storage.removeItem(`zhp_pending_payment:${userId}:${operation}`)
}
