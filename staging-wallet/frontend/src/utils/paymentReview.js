export function outcomeUncertain(error) {
  const status = error?.response?.status
  return !status || status >= 500 || [401, 429].includes(status) ||
    (status === 409 && /still processing/i.test(String(error?.response?.data?.detail)))
}

export function latestRequest() {
  let version = 0
  return { begin: () => ++version, invalidate: () => ++version, current: (token) => token === version }
}

export function confirmationMatches(data, account, bank) {
  return Boolean(data?.id && data.account_name && data.account_last4 === account.slice(-4) && data.bank_code === bank)
}
