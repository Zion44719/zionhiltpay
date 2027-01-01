import React, { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { paymentApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { useAuth } from '../context/AuthContext.jsx'
import { pendingPayment } from '../utils/paymentRequest'
import { latestRequest, confirmationMatches } from '../utils/paymentReview'
import { Alert } from '../components/UI.jsx'
import PaymentStatus from '../components/PaymentStatus.jsx'
import PaymentReview from '../components/PaymentReview.jsx'
import PaymentReceipt from '../components/PaymentReceipt.jsx'
import usePaymentReview from '../components/usePaymentReview'

export default function Withdraw() {
  const flow = usePaymentReview('withdraw')
  const { auth } = useAuth()
  const [pending, setPending] = useState(() => pendingPayment('withdraw', auth?.user_id)?.data)
  const [provider, setProvider] = useState(null)
  const [banks, setBanks] = useState([])
  const [beneficiary, setBeneficiary] = useState(null)
  const [amount, setAmount] = useState('')
  const [bankAccount, setBankAccount] = useState('')
  const [bankCode, setBankCode] = useState('')
  const [confirming, setConfirming] = useState(false)
  const requests = useRef(latestRequest())
  useEffect(() => {
    let active = true
    async function load() {
      try {
        const { data } = await paymentApi.config()
        const list = data.provider === 'paystack' ? (await paymentApi.banks()).data : []
        if (active) { setBanks(list); setProvider(data.provider) }
      } catch (err) { if (active) flow.setError(apiErrorMessage(err)) }
    }
    load()
    return () => { active = false; requests.current.invalidate() }
  }, [])
  const changeBank = (setter, value) => { requests.current.invalidate(); setBeneficiary(null); setter(value) }
  const review = async (event) => {
    event.preventDefault()
    if (confirming || flow.reviewing) return
    flow.setError('')
    if (provider === 'paystack' && !beneficiary) {
      const token = requests.current.begin(), account = bankAccount, bank = bankCode
      setConfirming(true)
      try {
        const { data } = await paymentApi.beneficiary({ account_number: account, bank_code: bank })
        if (!requests.current.current(token)) return
        if (!confirmationMatches(data, account, bank)) throw new Error('Bank confirmation does not match these details. Confirm again.')
        setBeneficiary({ ...data, confirmedAccount: account, confirmedBank: bank })
      } catch (err) { if (requests.current.current(token)) flow.setError(apiErrorMessage(err)) }
      finally { if (requests.current.current(token)) setConfirming(false) }
      return
    }
    if (provider === 'paystack' && (beneficiary.confirmedAccount !== bankAccount || beneficiary.confirmedBank !== bankCode)) {
      setBeneficiary(null); flow.setError('Bank details changed. Confirm the account again.'); return
    }
    flow.review({ amount: Number(amount), ...(provider === 'paystack' ? { beneficiary_id: beneficiary.id } : { bank_account_number: bankAccount, bank_code: bankCode }) })
  }
  const reset = () => { setPending(null); setAmount(''); setBankAccount(''); setBankCode(''); setBeneficiary(null); flow.startNew() }
  if (pending || flow.result?.payment_id) return <PaymentStatus initial={pending || flow.result} operation="withdraw" onNew={reset} />
  if (flow.result) return <PaymentReceipt payment={flow.result} operation="withdraw" destination={flow.quote?.destination} onNew={reset} />
  if (flow.step !== 'details' && flow.quote) return <PaymentReview flow={flow} operation="withdraw" />
  return <div className="max-w-md mx-auto px-4 sm:px-6 py-10">
    <Link to="/dashboard" className="zp-btn-ghost mb-4 text-sm">← Back to dashboard</Link>
    <p className="text-xs text-gold-400 uppercase mb-2">Step 1 of 3 · Details</p>
    <h1 className="font-display text-3xl text-white mb-2">Withdraw to bank</h1>
    <p className="text-slate-400 text-sm mb-6">Confirm the account holder, then review fees and the total before entering your PIN.</p>
    <Alert type="error">{flow.error}</Alert>
    <form onSubmit={review} className="zp-card p-6">
      <fieldset disabled={confirming || flow.reviewing} className="space-y-4">
        <div><label className="zp-label" htmlFor="withdraw-amount">Amount (₦)</label><input id="withdraw-amount" className="zp-input zp-amount" required type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label className="zp-label" htmlFor="withdraw-account">Bank account number</label><input id="withdraw-account" className="zp-input font-mono" required pattern="[0-9]{10}" maxLength={10} inputMode="numeric" value={bankAccount} onChange={(e) => changeBank(setBankAccount, e.target.value.replace(/\D/g, ''))} /></div>
        <div><label className="zp-label" htmlFor="withdraw-bank">Bank</label>{provider === 'paystack' ?
          <select id="withdraw-bank" className="zp-input" required value={bankCode} onChange={(e) => changeBank(setBankCode, e.target.value)}><option value="">Select your bank</option>{banks.map(bank => <option key={bank.code} value={bank.code}>{bank.name}</option>)}</select> :
          <input id="withdraw-bank" className="zp-input" required value={bankCode} onChange={(e) => changeBank(setBankCode, e.target.value)} placeholder="e.g. 058" />}</div>
        {beneficiary && <p role="status" className="text-teal-300 text-sm">{beneficiary.account_name} · ending {beneficiary.account_last4}</p>}
        <button type="submit" disabled={!provider} className="zp-btn-primary w-full">{confirming ? 'Confirming bank…' : flow.reviewing ? 'Preparing review…' : provider === 'paystack' && !beneficiary ? 'Confirm bank account' : 'Review withdrawal'}</button>
      </fieldset>
    </form>
  </div>
}
