import React, { useState } from 'react'
import { Link } from 'react-router-dom'
import { Alert } from '../components/UI.jsx'
import usePaymentReview from '../components/usePaymentReview'
import PaymentReview from '../components/PaymentReview.jsx'
import PaymentReceipt from '../components/PaymentReceipt.jsx'

export default function Transfer() {
  const flow = usePaymentReview('transfer')
  const [recipient, setRecipient] = useState('')
  const [amount, setAmount] = useState('')
  const [narration, setNarration] = useState('')
  if (flow.result) return <PaymentReceipt payment={flow.result} operation="transfer" destination={flow.quote?.destination}
    onNew={() => { setRecipient(''); setAmount(''); setNarration(''); flow.startNew() }} />
  if (flow.step !== 'details' && flow.quote) return <PaymentReview flow={flow} operation="transfer" />
  return <div className="max-w-md mx-auto px-4 sm:px-6 py-10">
    <Link to="/dashboard" className="zp-btn-ghost mb-4 text-sm">← Back to dashboard</Link>
    <p className="text-xs text-gold-400 uppercase mb-2">Step 1 of 3 · Details</p>
    <h1 className="font-display text-3xl text-white mb-2">Send money</h1>
    <p className="text-sm text-slate-400 mb-6">Confirm the recipient and review the fee and total before entering your PIN.</p>
    <Alert type="error">{flow.error}</Alert>
    <form className="zp-card p-6" onSubmit={(event) => { event.preventDefault(); flow.review({ recipient_identifier: recipient.trim(), amount: Number(amount), narration: narration || undefined }) }}>
      <fieldset disabled={flow.reviewing} className="space-y-4">
        <div><label className="zp-label" htmlFor="transfer-recipient">Recipient (email or phone)</label><input id="transfer-recipient" className="zp-input" required value={recipient} onChange={(e) => setRecipient(e.target.value)} placeholder="friend@example.com" /></div>
        <div><label className="zp-label" htmlFor="transfer-amount">Amount (₦)</label><input id="transfer-amount" className="zp-input zp-amount" required type="number" min="0.01" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} /></div>
        <div><label className="zp-label" htmlFor="transfer-note">Note (optional)</label><input id="transfer-note" className="zp-input" maxLength={500} value={narration} onChange={(e) => setNarration(e.target.value)} /></div>
        <button type="submit" className="zp-btn-primary w-full">{flow.reviewing ? 'Checking recipient and fees…' : 'Review transfer'}</button>
      </fieldset>
    </form>
  </div>
}
