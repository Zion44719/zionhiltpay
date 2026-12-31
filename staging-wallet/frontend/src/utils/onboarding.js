export function normalizePhone(raw) {
  let value = String(raw || '').replace(/[\s().-]/g, '')
  if (/^0[0-9]{10}$/.test(value)) value = '+234' + value.slice(1)
  else if (/^234[0-9]{10}$/.test(value)) value = '+' + value
  return /^\+[1-9][0-9]{9,14}$/.test(value) ? value : null
}

export function validateId(kind, raw) {
  const value = String(raw || '').replace(/[\s/-]/g, '').toUpperCase()
  if (kind === 'national_id') {
    return /^[0-9]{11}$/.test(value) && new Set(value).size > 1 ? '' : 'A National ID (NIN) is exactly 11 digits.'
  }
  return /^[A-Z0-9]{8,20}$/.test(value) && /[0-9]/.test(value) && new Set(value).size > 1
    ? '' : "A driver's license number is 8–20 letters/digits and includes a digit."
}
