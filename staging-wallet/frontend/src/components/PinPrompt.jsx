import React, { useState, useEffect, useRef, useId } from 'react'
import { Link } from 'react-router-dom'

export default function PinPrompt({ open, onCancel, onConfirm, loading, error, locked = false, summary }) {
  const [pin, setPin] = useState('')
  const input = useRef(null)
  const title = useId()
  useEffect(() => { setPin('') }, [open, error])
  useEffect(() => {
    if (!open) return
    const previous = document.activeElement
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    input.current?.focus()
    return () => { document.body.style.overflow = overflow; if (previous?.isConnected) previous.focus() }
  }, [open])

  if (!open) return null

  const submit = (e) => {
    e.preventDefault()
    if (loading || pin.length < 4) return
    onConfirm(pin)
    setPin('')
  }

  return (
    <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center px-4">
      <div role="dialog" aria-modal="true" aria-labelledby={title} className="zp-card w-full max-w-sm p-6" onKeyDown={(event) => {
        if (event.key === 'Escape' && !loading && !locked) { event.preventDefault(); onCancel() }
        if (event.key === 'Tab') {
          const fields = [...event.currentTarget.querySelectorAll('input:not(:disabled),button:not(:disabled),a[href]')]
          if (!fields.length) { event.preventDefault(); return }
          const first = fields[0], last = fields[fields.length - 1]
          if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
          else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
        }
      }}>
        {summary && <p className="text-xs uppercase text-gold-400 mb-2">Step 3 of 3 · PIN</p>}
        <h3 id={title} className="font-display text-xl text-white mb-1">Confirm with your PIN</h3>
        <p className="text-sm text-slate-400 mb-3">{summary || 'Enter your transaction PIN to authorize this action.'}</p>
        {(loading || locked) && <p role="status" className="text-xs text-amber-300 mb-4">{loading ? 'Submitting this payment. Please wait for the outcome.' : 'Outcome not confirmed. Retry this same payment; do not start another.'}</p>}
        {error && <p role="alert" className="text-sm text-red-300 mb-3">{error}</p>}
        <form onSubmit={submit}>
          <input
            ref={input}
            aria-label="Transaction PIN"
            disabled={loading}
            autoComplete="off"
            className="zp-input text-center tracking-[0.5em] text-2xl font-mono mb-4"
            maxLength={6}
            inputMode="numeric"
            type="password"
            value={pin}
            onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
            placeholder="••••"
          />
          <div className="flex gap-3">
            <button type="button" disabled={loading || locked} onClick={onCancel} className="zp-btn-secondary flex-1">Back to review</button>
            <button type="submit" disabled={loading || pin.length < 4} className="zp-btn-primary flex-1">
              {loading ? 'Confirming…' : 'Confirm'}
            </button>
          </div>
        </form>
        {locked && !loading && <Link to="/transactions" className="zp-btn-ghost mt-3 w-full text-sm">Check History — payment is not cancelled</Link>}
      </div>
    </div>
  )
}
