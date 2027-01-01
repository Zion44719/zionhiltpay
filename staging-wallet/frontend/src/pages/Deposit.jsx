import React, { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { pendingPayment } from '../utils/paymentRequest'
import { Alert } from '../components/UI.jsx'
import PaymentStatus from '../components/PaymentStatus.jsx'
import PaymentReview from '../components/PaymentReview.jsx'
import PaymentReceipt from '../components/PaymentReceipt.jsx'
import usePaymentReview from '../components/usePaymentReview'

export default function Deposit() {
  const flow = usePaymentReview('deposit')
  const { auth } = useAuth()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [pending, setPending] = useState(() => params.get('payment_id') ? { payment_id: params.get('payment_id') } : pendingPayment('deposit', auth?.user_id)?.data)
  const [amount, setAmount] = useState('')
  const reset = () => { setPending(null); setAmount(''); flow.startNew(); navigate('/deposit', { replace: true }) }
  if (pending || flow.result?.payment_id) return <PaymentStatus initial={pending || flow.result} operation="deposit" onNew={reset} />
  if (flow.result) return <PaymentReceipt payment={flow.result} operation="deposit" onNew={reset} />
  if (flow.step !== 'details' && flow.quote) return <PaymentReview flow={flow} operation="deposit" />
  return <div className="max-w-md mx-auto px-4 sm:px-6 py-10">
    <Link to="/dashboard" className="zp-btn-ghost mb-4 text-sm">← Back to dashboard</Link>
    <p className="text-xs text-gold-400 uppercase mb-2">Step 1 of 2 · Details</p>
    <h1 className="font-display text-3xl text-white mb-2">Fund your wallet</h1>
    <p className="text-slate-400 text-sm mb-6">Review the amount before continuing to the provider. Your wallet is credited only after confirmation.</p>
    <Alert type="error">{flow.error}</Alert>
    <form className="zp-card p-6" onSubmit={(event) => { event.preventDefault(); flow.review({ amount: Number(amount), narration: 'Wallet funding' }) }}>
      <fieldset disabled={flow.reviewing} className="space-y-4">
        <div><label className="zp-label" htmlFor="deposit-amount">Amount (₦)</label><input id="deposit-amount" className="zp-input zp-amount" required type="number" min="0.01" max="5000000" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <button type="submit" className="zp-btn-primary w-full">{flow.reviewing ? 'Preparing review…' : 'Review deposit'}</button>
      </fieldset>
    </form>
  </div>
}
