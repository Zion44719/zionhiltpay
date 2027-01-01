import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { formatNaira } from '../utils/format'
import { Alert } from './UI.jsx'
import PinPrompt from './PinPrompt.jsx'

export default function PaymentReview({ flow, operation }) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => { const timer = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(timer) }, [])
  const quote = flow.quote
  if (!quote) return null
  const expired = flow.stale || Date.parse(quote.expires_at) <= now
  return <div className="max-w-md mx-auto px-4 sm:px-6 py-10">
    <p className="text-xs uppercase text-gold-400 mb-3">Step 2 of {operation === 'deposit' ? '2' : '3'} · Review</p>
    <h1 className="font-display text-3xl text-white mb-5">Review {operation === 'withdraw' ? 'withdrawal' : operation}</h1>
    <Alert type="error">{flow.error}</Alert>
    <div className="zp-card p-6 space-y-4">
      {quote.destination && <div className="border-b border-ink-700 pb-4">
        <p className="zp-label">{operation === 'transfer' ? 'Recipient' : 'Confirmed bank account'}</p>
        <p className="text-white break-words">{quote.destination.name}</p>
        <p className="text-sm text-slate-400 break-words">{quote.destination.identifier || `Account ending ${quote.destination.account_last4} · bank ${quote.destination.bank_code}`}</p>
      </div>}
      <dl className="space-y-3 text-sm">
        <div className="flex justify-between gap-3"><dt>Amount</dt><dd>{formatNaira(quote.amount)}</dd></div>
        <div className="flex justify-between gap-3"><dt>{operation === 'deposit' ? 'Wallet funding fee' : 'Fee'}</dt><dd>{formatNaira(quote.fee_amount)}</dd></div>
        <div className="flex justify-between gap-3 text-white font-semibold border-t border-ink-700 pt-3"><dt>{operation === 'deposit' ? 'Total before provider charges' : 'Total wallet debit'}</dt><dd>{formatNaira(quote.total)}</dd></div>
      </dl>
      {flow.payload?.narration && <p className="text-sm text-slate-400 break-words">Note: {flow.payload.narration}</p>}
      {quote.fee_note && <p className="text-xs text-slate-400">{quote.fee_note}</p>}
      <p className="text-xs text-slate-500">{expired ? 'Quote expired or changed. Refresh before continuing.' : 'Server-calculated quote, valid for two minutes. Editing details requires a new review.'}</p>
      {flow.uncertain && <p role="status" className="text-sm text-amber-300">The outcome is not confirmed. Retry this same payment or check History before starting another. Leaving does not cancel it.</p>}
      <div className="flex gap-3">
        <button onClick={flow.edit} disabled={flow.busy || flow.reviewing || flow.uncertain} className="zp-btn-secondary">Back / Edit</button>
        {expired && !flow.uncertain ? <button onClick={flow.refresh} disabled={flow.reviewing} className="zp-btn-primary flex-1">{flow.reviewing ? 'Refreshing…' : 'Refresh review'}</button> :
          <button onClick={flow.authorize} disabled={flow.busy || flow.reviewing} className="zp-btn-primary flex-1">{flow.busy ? 'Submitting…' : operation === 'deposit' ? (flow.uncertain ? 'Retry same deposit' : 'Continue to payment') : 'Enter PIN'}</button>}
      </div>
    </div>
    <Link to="/transactions" className="zp-btn-ghost mt-4 text-sm">View transaction history</Link>
    <PinPrompt open={operation !== 'deposit' && (flow.step === 'pin' || flow.uncertain)}
      onCancel={flow.back} onConfirm={flow.submit} loading={flow.busy} error={flow.pinError}
      locked={flow.uncertain} summary={`${quote.destination?.name || 'Recipient'} · ${formatNaira(quote.total)} total wallet debit`} />
  </div>
}
