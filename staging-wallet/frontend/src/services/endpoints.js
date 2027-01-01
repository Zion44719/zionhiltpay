import { api, getStoredAuth } from './api'
import { postPayment } from '../utils/paymentRequest'

const payment = (operation, payload) => postPayment(api, operation, payload, { userId: getStoredAuth()?.user_id })

export const authApi = {
  registrationOptions: () => api.get('/api/auth/registration-options'),
  usernameAvailable: (username) => api.get('/api/auth/username-available', { params: { username } }),
  register: (payload) => api.post('/api/auth/register', payload),
  verifyOtp: (payload) => api.post('/api/auth/otp/verify', payload),
  resendOtp: (payload) => api.post('/api/auth/otp/resend', payload),
  login: (payload) => api.post('/api/auth/login', payload),
  logout: (refresh_token) => api.post('/api/auth/logout', { refresh_token }),
  setPin: (payload) => api.post('/api/auth/pin/set', payload),
  changePin: (payload) => api.post('/api/auth/pin/change', payload),
  verifyPin: (payload) => api.post('/api/auth/pin/verify', payload),
  me: () => api.get('/api/auth/me'),
}

export const walletApi = {
  quote: (payload) => api.post('/api/wallet/quote', payload),
  balance: () => api.get('/api/wallet/balance'),
  deposit: (payload) => payment('deposit', payload),
  transfer: (payload) => payment('transfer', payload),
  withdraw: (payload) => payment('withdraw', payload),
  transactions: (page = 1, page_size = 20) =>
    api.get('/api/wallet/transactions', { params: { page, page_size } }),
  transaction: (id) => api.get(`/api/wallet/transactions/${id}`),
}

export const paymentApi = {
  config: () => api.get('/api/payments/config'),
  banks: () => api.get('/api/payments/banks'),
  beneficiary: (payload) => api.post('/api/payments/beneficiaries', payload),
  get: (id) => api.get(`/api/payments/${id}`),
  mine: () => api.get('/api/payments'),
  admin: () => api.get('/api/admin/payments'),
  retry: (id) => api.post(`/api/admin/payments/${id}/retry`),
  cancel: (id, reason) => api.post(`/api/admin/payments/${id}/cancel`, { reason }),
  issues: () => api.get('/api/admin/reconciliation/issues'),
  runs: () => api.get('/api/admin/reconciliation/runs'),
  reconcile: (payload) => api.post('/api/admin/reconciliation/runs', payload),
  settlements: () => api.get('/api/admin/settlements'),
  bankReceipt: (id, payload) => api.post(`/api/admin/settlements/${id}/bank-receipt`, payload),
}

export const deviceApi = {
  list: () => api.get('/api/devices'),
  register: (payload) => api.post('/api/devices', payload),
  fileClaim: (payload) => api.post('/api/devices/claims', payload),
  myClaims: () => api.get('/api/devices/claims/mine'),
}

export const adminApi = {
  users: (params) => api.get('/api/admin/users', { params }),
  user: (id) => api.get(`/api/admin/users/${id}`),
  freeze: (id, reason) => api.post(`/api/admin/users/${id}/freeze`, { reason }),
  unfreeze: (id) => api.post(`/api/admin/users/${id}/unfreeze`),
  fraudFlags: (resolved) => api.get('/api/admin/fraud-flags', { params: { resolved } }),
  resolveFraudFlag: (id, resolution_note) =>
    api.post(`/api/admin/fraud-flags/${id}/resolve`, { resolution_note }),
  claims: (status) => api.get('/api/admin/claims', { params: { status } }),
  reviewClaim: (id, payload) => api.post(`/api/admin/claims/${id}/review`, payload),
  stats: () => api.get('/api/admin/stats'),
  auditLogs: (page = 1, page_size = 50) =>
    api.get('/api/admin/audit-logs', { params: { page, page_size } }),
  getConfig: () => api.get('/api/admin/config'),
  updateConfig: (payload) => api.patch('/api/admin/config', payload),
}
