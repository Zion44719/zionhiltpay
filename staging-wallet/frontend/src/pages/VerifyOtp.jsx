import React, { useState, useEffect } from 'react'
import { useNavigate, useLocation, Link } from 'react-router-dom'
import { authApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { Alert } from '../components/UI.jsx'

export default function VerifyOtp() {
  const navigate = useNavigate()
  const location = useLocation()
  const [challenge, setChallenge] = useState(() => {
    if (location.state?.challenge_id) return location.state
    try { return JSON.parse(sessionStorage.getItem('zhp_verification') || 'null') } catch { return null }
  })

  const [code, setCode] = useState('')
  const [error, setError] = useState('')
  const [info, setInfo] = useState('')
  const [loading, setLoading] = useState(false)
  const [cooldown, setCooldown] = useState(() => challenge?.resend_available_at
    ? Math.max(0, Math.ceil((Date.parse(challenge.resend_available_at) - Date.now()) / 1000))
    : challenge?.resend_after_seconds || 0)
  const [resending, setResending] = useState(false)
  const codeLength = challenge?.code_length || 6

  useEffect(() => {
    if (!challenge?.challenge_id) {
      navigate('/register')
    } else {
      sessionStorage.setItem('zhp_verification', JSON.stringify(challenge))
    }
  }, [challenge, navigate])

  useEffect(() => {
    if (cooldown <= 0) return
    const timer = setTimeout(() => setCooldown((c) => c - 1), 1000)
    return () => clearTimeout(timer)
  }, [cooldown])

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setInfo('')
    setLoading(true)
    try {
      await authApi.verifyOtp({ challenge_id: challenge.challenge_id, code })
      sessionStorage.removeItem('zhp_verification')
      navigate('/login', { state: { justVerified: true } })
    } catch (err) {
      setError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  const resend = async () => {
    setError('')
    setInfo('')
    setResending(true)
    try {
      const { data } = await authApi.resendOtp({ challenge_id: challenge.challenge_id })
      setChallenge(data)
      // Replace the history state too, so a reload cannot restore the old challenge.
      navigate('/verify-otp', { replace: true, state: data })
      setCode('')
      setInfo(`A new code has been sent via ${data.otp_channel}.`)
      setCooldown(data.resend_after_seconds)
    } catch (err) {
      setError(apiErrorMessage(err))
      const retry = Number(err?.response?.headers?.['retry-after'])
      if (retry > 0) setCooldown(retry)
    } finally {
      setResending(false)
    }
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">Verify your account</h1>
      <p className="text-slate-400 text-sm mb-8">
        We sent a {String(challenge?.otp_channel || '').toUpperCase()} code to {challenge?.target}.
        {challenge?.expires_at && <> It expires at {new Date(challenge.expires_at).toLocaleTimeString()}.</>}
      </p>
      {challenge?.account_number && <p className="text-sm text-gold-400 mb-6">Your wallet number: {challenge.account_number}. This is an internal wallet identifier.</p>}

      <Alert type="error">{error}</Alert>
      <Alert type="success">{info}</Alert>

      <form onSubmit={submit} className="zp-card p-6 space-y-4">
        <div>
          <label className="zp-label">{codeLength}-digit code</label>
          <input
            className="zp-input text-center tracking-[0.5em] text-2xl font-mono"
            required
            maxLength={codeLength}
            inputMode="numeric"
            value={code}
            onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
            placeholder={'0'.repeat(codeLength)}
          />
        </div>
        <button type="submit" disabled={loading || resending || !challenge?.challenge_id || code.length !== codeLength} className="zp-btn-primary w-full">
          {loading ? 'Verifying…' : 'Verify'}
        </button>
        <button
          type="button"
          onClick={resend}
          disabled={cooldown > 0 || resending || loading}
          className="zp-btn-ghost w-full text-sm"
        >
          {resending ? 'Sending…' : cooldown > 0 ? `Resend code in ${cooldown}s` : 'Resend code'}
        </button>
      </form>

      <p className="text-center text-sm text-slate-500 mt-6">
        Wrong details? <Link to="/register" className="text-gold-400 hover:underline">Start over</Link>
      </p>
    </div>
  )
}
