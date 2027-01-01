import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { paymentApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { clearPendingPayment, pendingPayment } from '../utils/paymentRequest'
import { useAuth } from '../context/AuthContext.jsx'
import { formatNaira } from '../utils/format'
import { Alert } from './UI.jsx'

const terminal = ['succeeded', 'failed', 'reversed', 'cancelled']
const labels = { queued: 'Payment queued', initializing: 'Preparing checkout', awaiting_payment: 'Awaiting payment',
  submitting: 'Sending withdrawal', pending: 'Withdrawal processing', succeeded: 'Payment complete',
  failed: 'Payment failed', reversed: 'Payment reversed', review: 'Payment needs review',
  blocked: 'Withdrawal blocked', cancel_requested: 'Checking withdrawal cancellation', cancelled: 'Withdrawal cancelled' }

export default function PaymentStatus({ initial, operation, onNew }) {
  const [payment, setPayment] = useState(initial)
  const [error, setError] = useState('')
  const { auth } = useAuth()
  useEffect(() => {
    let active = true, timer
    async function refresh() {
      try {
        const { data } = await paymentApi.get(initial.payment_id)
        if (!active) return
        setPayment(data)
        setError('')
        if (terminal.includes(data.payment_status)) {
          const pending = pendingPayment(data.operation, auth?.user_id)
          if (pending?.data?.payment_id === data.payment_id) clearPendingPayment(data.operation, auth?.user_id)
        } else timer = setTimeout(refresh, 3000)
      } catch (err) {
        if (active) { setError(apiErrorMessage(err)); timer = setTimeout(refresh, 5000) }
      }
    }
    refresh()
    return () => { active = false; clearTimeout(timer) }
  }, [initial.payment_id, auth?.user_id])
  const kind = payment.operation || operation
  const state = payment.payment_status || 'queued'
  return <div className="max-w-md mx-auto px-4 py-12">
    <h1 className="font-display text-2xl text-white mb-3">{labels[state] || 'Checking payment'}</h1>
    <p className="text-slate-300 mb-2">{payment.amount && formatNaira(payment.amount)}</p>
    {payment.amount != null && <p className="text-sm text-slate-400 mb-3">Fee: {formatNaira(payment.fee_amount)} · {kind === 'deposit' ? 'Wallet credit' : 'Total wallet debit'}: {formatNaira(Number(payment.amount) + (kind === 'deposit' ? 0 : Number(payment.fee_amount || 0)))}</p>}
    <p className="text-slate-500 text-xs font-mono break-all mb-6">{payment.reference}</p>
    <Alert type="error">{error}</Alert>
    {!terminal.includes(state) && <p className="text-sm text-slate-400 mb-5">You can return to Dashboard or History and reopen Payment details. Leaving this page does not cancel or undo this payment.</p>}
    {!terminal.includes(state) && kind === 'withdraw' && <p className="text-sm text-slate-400 mb-5">Funds are reserved while we confirm the outcome. You can leave this page and check again from your history.</p>}
    {state === 'failed' && <p className="text-sm text-slate-400 mb-5">This payment did not complete. Any withdrawal reservation has been released.</p>}
    {state === 'blocked' && <p className="text-sm text-slate-400 mb-5">Bank withdrawals are unavailable while our payment provider approves payouts. Contact support to review this withdrawal and release eligible reserved funds.</p>}
    {state === 'cancel_requested' && <p className="text-sm text-slate-400 mb-5">We’re checking with the payment provider before releasing your reserved funds.</p>}
    {state === 'cancelled' && <p className="text-sm text-slate-400 mb-5">This withdrawal was cancelled. The amount and fee are available in your wallet again. No withdrawal debit was posted.</p>}
    {state === 'reversed' && <p className="text-sm text-slate-400 mb-5">The provider reversed this payment. Check your wallet and transaction history for the adjustment.</p>}
    {state === 'review' && <p className="text-sm text-slate-400 mb-5">Contact support with this reference. Withdrawal funds remain reserved until the outcome is confirmed.</p>}
    {payment.last_error === 'checkout_response_unavailable' && <p className="text-sm text-slate-400 mb-5">We couldn’t recover the checkout link. Contact support with this reference, or start a new deposit. This payment will remain in your history.</p>}
    {payment.checkout_url && state === 'awaiting_payment' && <a className="zp-btn-primary inline-block mb-5" href={payment.checkout_url}>Continue to Paystack</a>}
    <div className="flex gap-3 flex-wrap">
      <Link to="/dashboard" className="zp-btn-secondary">Dashboard</Link>
      <Link to="/transactions" className="zp-btn-secondary">History</Link>
      {onNew && (terminal.includes(state) || (kind === 'deposit' && payment.last_error === 'checkout_response_unavailable')) &&
        <button className="zp-btn-primary" onClick={() => {
          if (pendingPayment(kind, auth?.user_id)?.data?.payment_id === payment.payment_id) clearPendingPayment(kind, auth?.user_id)
          onNew()
        }}>Start another</button>}
    </div>
  </div>
}
