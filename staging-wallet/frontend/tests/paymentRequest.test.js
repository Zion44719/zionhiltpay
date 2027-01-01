import { test } from 'node:test'
import assert from 'node:assert/strict'
import { webcrypto } from 'node:crypto'
import { postPayment, pendingPayment, clearPendingPayment } from '../src/utils/paymentRequest.js'

function fixture() {
  const values = new Map()
  const calls = []
  const storage = { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value), removeItem: (key) => values.delete(key) }
  let failure
  const client = { post: async (...args) => { calls.push(args); if (failure) throw failure; return { status: 201 } } }
  const options = { userId: 'customer-one', storage, crypto: webcrypto }
  const send = (payload = { amount: 100, pin: '5294' }, operation = 'transfer', overrides = {}) => postPayment(client, operation, payload, { ...options, ...overrides })
  return { values, calls, send, fail: (error) => { failure = error } }
}

test('refreshing an authorization quote preserves the retry key and stores no quote token', async () => {
  const f = fixture()
  f.fail(new Error('timeout'))
  await assert.rejects(f.send({ amount: 100, pin: '5294', quote_token: 'private-first-quote' }))
  await assert.rejects(f.send({ amount: 100, pin: '5294', quote_token: 'private-second-quote' }))
  assert.equal(f.calls[0][2].headers['Idempotency-Key'], f.calls[1][2].headers['Idempotency-Key'])
  assert.ok(!JSON.stringify([...f.values]).includes('private-first-quote'))
})

test('network failure retains a key across retries; PIN changes do not change payment intent', async () => {
  const f = fixture()
  f.fail(new Error('connection lost'))
  await assert.rejects(f.send())
  f.fail(undefined)
  await f.send({ amount: 100, pin: '6382' })
  assert.equal(f.calls[0][2].headers['Idempotency-Key'], f.calls[1][2].headers['Idempotency-Key'])
  assert.equal(f.values.size, 0)
})

test('a new intentional payment after a success gets a new key', async () => {
  const f = fixture()
  await f.send()
  await f.send()
  assert.notEqual(f.calls[0][2].headers['Idempotency-Key'], f.calls[1][2].headers['Idempotency-Key'])
})

test('5xx and throttled requests preserve a key; terminal declines permit a new attempt', async () => {
  const f = fixture()
  for (const status of [500, 429, 402]) {
    f.fail({ response: { status } })
    await assert.rejects(f.send())
  }
  assert.equal(new Set(f.calls.map((call) => call[2].headers['Idempotency-Key'])).size, 1)
  f.fail(undefined)
  await f.send()
  assert.notEqual(f.calls[2][2].headers['Idempotency-Key'], f.calls[3][2].headers['Idempotency-Key'])
})

test('pending keys are scoped to user, operation and payment details', async () => {
  const f = fixture()
  f.fail(new Error('timeout'))
  await assert.rejects(f.send())
  await assert.rejects(f.send({ amount: 101, pin: '5294' }))
  await assert.rejects(f.send(undefined, 'deposit'))
  await assert.rejects(f.send(undefined, 'transfer', { userId: 'customer-two' }))
  assert.equal(new Set(f.calls.map((call) => call[2].headers['Idempotency-Key'])).size, 4)
  assert.ok(!JSON.stringify([...f.values]).includes('5294'))
})

test('concurrent duplicate submissions share a key', async () => {
  const f = fixture()
  f.fail(new Error('timeout'))
  await Promise.allSettled([f.send(), f.send()])
  assert.equal(f.calls.length, 1)
})

test('concurrent successful submissions coalesce even with an immediate response', async () => {
  const f = fixture()
  await Promise.all([f.send(), f.send()])
  assert.equal(f.calls.length, 1)
})

test('accepted provider payments retain their key until a terminal outcome is observed', async () => {
  const values = new Map(), calls = []
  const storage = { getItem: (key) => values.get(key), setItem: (key, value) => values.set(key, value), removeItem: (key) => values.delete(key) }
  const data = { payment_id: 'payment-one', amount: 100, payment_status: 'queued' }
  const client = { post: async (...args) => { calls.push(args); return { status: 202, data } } }
  const options = { userId: 'one', storage, crypto: webcrypto }
  const send = () => postPayment(client, 'withdraw', { amount: 100, pin: '5294', beneficiary_id: 'beneficiary-one' }, options)
  await send(); await send()
  assert.equal(calls[0][2].headers['Idempotency-Key'], calls[1][2].headers['Idempotency-Key'])
  assert.deepEqual(pendingPayment('withdraw', 'one', storage).data, data)
  clearPendingPayment('withdraw', 'one', storage)
  await send()
  assert.notEqual(calls[1][2].headers['Idempotency-Key'], calls[2][2].headers['Idempotency-Key'])
})
