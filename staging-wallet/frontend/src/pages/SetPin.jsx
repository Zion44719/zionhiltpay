import React, { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { authApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { Alert } from '../components/UI.jsx'
import { useAuth } from '../context/AuthContext.jsx'

export default function SetPin() {
  const navigate = useNavigate()
  const { profile, auth, refreshProfile } = useAuth()
  const hasPin = profile?.pin_set ?? auth?.pin_set
  const [currentPin, setCurrentPin] = useState('')
  const [pin, setPin] = useState('')
  const [confirmPin, setConfirmPin] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const payload = { pin, confirm_pin: confirmPin }
      if (hasPin) await authApi.changePin({ ...payload, current_pin: currentPin })
      else await authApi.setPin(payload)
      await refreshProfile()
      navigate('/dashboard')
    } catch (err) {
      setError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">{hasPin ? 'Change' : 'Set'} your transaction PIN</h1>
      <p className="text-slate-400 text-sm mb-8">
        A 4-6 digit PIN, separate from your password, used to authorize transfers and withdrawals.
      </p>

      <Alert type="error">{error}</Alert>

      <form onSubmit={submit} className="zp-card p-6 space-y-4">
        {hasPin && (
          <div>
            <label className="zp-label" htmlFor="current-pin">Current PIN</label>
            <input id="current-pin" className="zp-input" required type="password" inputMode="numeric"
              maxLength={6} autoComplete="off" value={currentPin}
              onChange={(e) => setCurrentPin(e.target.value.replace(/\D/g, ''))} />
          </div>
        )}
        <div>
          <label className="zp-label">New PIN</label>
          <input
            className="zp-input text-center tracking-[0.5em] text-2xl font-mono"
            required
            maxLength={6}
            inputMode="numeric"
            type="password"
            value={pin}
            onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
            placeholder="••••"
          />
        </div>
        <div>
          <label className="zp-label">Confirm PIN</label>
          <input
            className="zp-input text-center tracking-[0.5em] text-2xl font-mono"
            required
            maxLength={6}
            inputMode="numeric"
            type="password"
            value={confirmPin}
            onChange={(e) => setConfirmPin(e.target.value.replace(/\D/g, ''))}
            placeholder="••••"
          />
        </div>
        <button type="submit" disabled={loading || pin.length < 4 || confirmPin.length < 4 || (hasPin && currentPin.length < 4)} className="zp-btn-primary w-full">
          {loading ? 'Saving…' : hasPin ? 'Change PIN' : 'Set PIN and continue'}
        </button>
      </form>
    </div>
  )
}
