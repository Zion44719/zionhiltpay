import { test } from 'node:test'
import assert from 'node:assert/strict'
import { outcomeUncertain, latestRequest, confirmationMatches } from '../src/utils/paymentReview.js'

test('late bank confirmation is invalidated by edits, newer lookup, or unmount', () => {
  const guard = latestRequest()
  const first = guard.begin()
  guard.invalidate()
  assert.equal(guard.current(first), false)
  const second = guard.begin()
  const third = guard.begin()
  assert.equal(guard.current(second), false)
  assert.equal(guard.current(third), true)
  guard.invalidate()
  assert.equal(guard.current(third), false)
})

test('confirmation must match requested bank and account suffix', () => {
  const result = { id: 'beneficiary', account_name: 'Synthetic Holder', account_last4: '6789', bank_code: '058' }
  assert.equal(confirmationMatches(result, '0123456789', '058'), true)
  assert.equal(confirmationMatches(result, '0123456790', '058'), false)
  assert.equal(confirmationMatches(result, '0123456789', '044'), false)
  assert.equal(confirmationMatches({ ...result, account_name: '' }, '0123456789', '058'), false)
})

test('uncertain outcomes keep payment editing locked; quote rejection permits review', () => {
  assert.equal(outcomeUncertain(new Error('timeout')), true)
  for (const status of [500, 503, 401, 429]) assert.equal(outcomeUncertain({ response: { status } }), true)
  assert.equal(outcomeUncertain({ response: { status: 409, data: { detail: 'This payment is still processing' } } }), true)
  for (const status of [400, 402, 403, 422]) assert.equal(outcomeUncertain({ response: { status } }), false)
  assert.equal(outcomeUncertain({ response: { status: 409, data: { detail: 'Quote expired. Review again.' } } }), false)
})
