import React, { useState, useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { walletApi, paymentApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { formatNaira } from '../utils/format'
import { Alert } from '../components/UI.jsx'
import PinPrompt from '../components/PinPrompt.jsx'
import PaymentStatus from '../components/PaymentStatus.jsx'
import { pendingPayment } from '../utils/paymentRequest'
import { useAuth } from '../context/AuthContext.jsx'

export default function Withdraw() {
  const navigate = useNavigate()
  const { auth } = useAuth()
  const [pending, setPending] = useState(() => pendingPayment('withdraw', auth?.user_id)?.data)
  const [provider, setProvider] = useState(null)
  const [banks, setBanks] = useState([])
  const [beneficiary, setBeneficiary] = useState(null)
  const [amount, setAmount] = useState('')
  const [bankAccount, setBankAccount] = useState('')
  const [bankCode, setBankCode] = useState('')
  const [error, setError] = useState('')
  const [pinOpen, setPinOpen] = useState(false)
  const [pinError, setPinError] = useState('')
  const [loading, setLoading] = useState(false)
  const [success, setSuccess] = useState(null)

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const { data } = await paymentApi.config()
        if (data.provider === 'paystack') {
          const response = await paymentApi.banks()
          if (active) setBanks(response.data)
        }
        if (active) setProvider(data.provider)
      } catch (err) { if (active) setError(apiErrorMessage(err)) }
    }
    load()
    return () => { active = false }
  }, [])

  const openConfirm = async (e) => {
    e.preventDefault()
    setError('')
    if (!amount || Number(amount) <= 0 || bankAccount.length !== 10 || !bankCode) {
      setError('Enter a valid amount and 10-digit account number.')
      return
    }
    if (provider === 'paystack' && !beneficiary) {
      setLoading(true)
      try {
        const { data } = await paymentApi.beneficiary({ account_number: bankAccount, bank_code: bankCode })
        setBeneficiary(data)
      } catch (err) { setError(apiErrorMessage(err)) } finally { setLoading(false) }
      return
    }
    setPinOpen(true)
  }

  const confirmWithdraw = async (pin) => {
    setLoading(true)
    setPinError('')
    try {
      const { data } = await walletApi.withdraw({
        amount: Number(amount),
        pin,
        ...(provider === 'paystack' ? { beneficiary_id: beneficiary.id } : { bank_account_number: bankAccount, bank_code: bankCode }),
      })
      setPinOpen(false)
      if (data.payment_id) setPending(data)
      else setSuccess(data)
    } catch (err) {
      setPinError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  if (pending) return <PaymentStatus initial={pending} operation="withdraw" onNew={() => setPending(null)} />
  if (success) {
    return (
      <div className="max-w-md mx-auto px-4 sm:px-6 py-16 text-center">
        <div className="w-14 h-14 rounded-full bg-teal-500/15 border border-teal-500/40 text-teal-300 flex items-center justify-center mx-auto mb-5 text-2xl">✓</div>
        <h1 className="font-display text-2xl text-white mb-2">Withdrawal initiated</h1>
        <p className="text-slate-400 text-sm mb-1">{formatNaira(success.amount)} is on its way to your bank account.</p>
        <p className="text-slate-500 text-xs font-mono mb-8">{success.reference}</p>
        <button onClick={() => navigate('/dashboard')} className="zp-btn-primary">Back to dashboard</button>
      </div>
    )
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">Withdraw to bank</h1>
      <p className="text-slate-400 text-sm mb-8">A flat withdrawal fee applies; a share still returns to you as rewards and insurance coverage.</p>

      <Alert type="error">{error}</Alert>

      <form onSubmit={openConfirm} className="zp-card p-6 space-y-4">
        <div>
          <label className="zp-label">Amount (₦)</label>
          <input className="zp-input zp-amount" required type="number" min="1" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0.00" />
        </div>
        <div>
          <label className="zp-label">Bank account number (NUBAN)</label>
          <input className="zp-input font-mono" required maxLength={10} value={bankAccount} onChange={(e) => { setBankAccount(e.target.value.replace(/\D/g, '')); setBeneficiary(null) }} placeholder="0123456789" />
        </div>
        <div>
          <label className="zp-label">Bank code</label>
          {provider === 'paystack' ? <select className="zp-input" required value={bankCode} onChange={(e) => { setBankCode(e.target.value); setBeneficiary(null) }}>
            <option value="">Select your bank</option>{banks.map((bank) => <option key={bank.code} value={bank.code}>{bank.name}</option>)}
          </select> : <input className="zp-input font-mono" required value={bankCode} onChange={(e) => setBankCode(e.target.value)} placeholder="e.g. 058" />}
        </div>
        {beneficiary && <p className="text-teal-300 text-sm">{beneficiary.account_name} · ending {beneficiary.account_last4}</p>}
        <button type="submit" disabled={!provider || loading} className="zp-btn-primary w-full">{loading ? 'Confirming…' : provider === 'paystack' && !beneficiary ? 'Confirm bank account' : 'Review withdrawal'}</button>
      </form>

      <PinPrompt
        open={pinOpen}
        onCancel={() => { setPinOpen(false); setPinError('') }}
        onConfirm={confirmWithdraw}
        loading={loading}
        error={pinError}
      />
    </div>
  )
}
