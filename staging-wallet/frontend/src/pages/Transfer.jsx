import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { walletApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { formatNaira } from '../utils/format'
import { Alert } from '../components/UI.jsx'
import PinPrompt from '../components/PinPrompt.jsx'

export default function Transfer() {
  const navigate = useNavigate()
  const [recipient, setRecipient] = useState('')
  const [amount, setAmount] = useState('')
  const [narration, setNarration] = useState('')
  const [error, setError] = useState('')
  const [pinOpen, setPinOpen] = useState(false)
  const [pinError, setPinError] = useState('')
  const [loading, setLoading] = useState(false)
  const [success, setSuccess] = useState(null)

  const openConfirm = (e) => {
    e.preventDefault()
    setError('')
    if (!recipient || !amount || Number(amount) <= 0) {
      setError('Enter a valid recipient and amount.')
      return
    }
    setPinOpen(true)
  }

  const confirmTransfer = async (pin) => {
    setLoading(true)
    setPinError('')
    try {
      const { data } = await walletApi.transfer({
        recipient_identifier: recipient,
        amount: Number(amount),
        pin,
        narration: narration || undefined,
      })
      setPinOpen(false)
      setSuccess(data)
    } catch (err) {
      setPinError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  if (success) {
    return (
      <div className="max-w-md mx-auto px-4 sm:px-6 py-16 text-center">
        <div className="w-14 h-14 rounded-full bg-teal-500/15 border border-teal-500/40 text-teal-300 flex items-center justify-center mx-auto mb-5 text-2xl">✓</div>
        <h1 className="font-display text-2xl text-white mb-2">Transfer complete</h1>
        <p className="text-slate-400 text-sm mb-1">{formatNaira(success.amount)} sent successfully.</p>
        <p className="text-slate-500 text-xs font-mono mb-8">{success.reference}</p>
        <div className="flex gap-3 justify-center">
          <button onClick={() => { setSuccess(null); setRecipient(''); setAmount(''); setNarration('') }} className="zp-btn-secondary">Send another</button>
          <button onClick={() => navigate('/dashboard')} className="zp-btn-primary">Back to dashboard</button>
        </div>
      </div>
    )
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">Send money</h1>
      <p className="text-slate-400 text-sm mb-8">A share of the fee comes back to you as cashback and device-insurance coverage.</p>

      <Alert type="error">{error}</Alert>

      <form onSubmit={openConfirm} className="zp-card p-6 space-y-4">
        <div>
          <label className="zp-label">Recipient (email or phone)</label>
          <input className="zp-input" required value={recipient} onChange={(e) => setRecipient(e.target.value)} placeholder="friend@example.com" />
        </div>
        <div>
          <label className="zp-label">Amount (₦)</label>
          <input className="zp-input zp-amount" required type="number" min="1" step="0.01" value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0.00" />
        </div>
        <div>
          <label className="zp-label">Note (optional)</label>
          <input className="zp-input" value={narration} onChange={(e) => setNarration(e.target.value)} placeholder="What's this for?" />
        </div>
        <button type="submit" className="zp-btn-primary w-full">Review transfer</button>
      </form>

      <PinPrompt
        open={pinOpen}
        onCancel={() => { setPinOpen(false); setPinError('') }}
        onConfirm={confirmTransfer}
        loading={loading}
        error={pinError}
      />
    </div>
  )
}
