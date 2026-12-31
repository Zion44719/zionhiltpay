import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizePhone, validateId } from '../src/utils/onboarding.js'

test('local and international Nigerian phone forms agree', () => {
  for (const input of ['08012345678','2348012345678','+234 801 234 5678']) assert.equal(normalizePhone(input),'+2348012345678')
  assert.equal(normalizePhone('12345'),null)
})
test('NIN format validation rejects incomplete and non-ASCII input', () => {
  assert.equal(validateId('national_id','12345678901'),'')
  for (const input of ['12345','11111111111','１２３４５６７８９０１','ABC12345678']) assert.ok(validateId('national_id',input))
})
test('license formats accept case/separators and require a digit', () => {
  assert.equal(validateId('drivers_license','test-lic/1234'),'')
  for (const input of ['ABC','ABCDEFGHIJ','11111111']) assert.ok(validateId('drivers_license',input))
})
