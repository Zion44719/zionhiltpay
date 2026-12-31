import React, { useState } from 'react'
import { useNavigate, Link } from 'react-router-dom'
import { authApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { Alert } from '../components/UI.jsx'

export default function Register() {
  const navigate = useNavigate()
  const [form, setForm] = useState({
    full_name: '', email: '', phone_number: '', password: '', preferred_otp_channel: 'email',
  })
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const update = (key) => (e) => setForm({ ...form, [key]: e.target.value })

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const { data } = await authApi.register(form)
      navigate('/verify-otp', {
        state: data,
      })
    } catch (err) {
      setError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">Create your wallet</h1>
      <p className="text-slate-400 text-sm mb-8">Takes about a minute. No card required to sign up.</p>

      <Alert type="error">{error}</Alert>

      <form onSubmit={submit} className="zp-card p-6 space-y-4">
        <div>
          <label className="zp-label">Full name</label>
          <input className="zp-input" required value={form.full_name} onChange={update('full_name')} placeholder="Ada Lovelace" />
        </div>
        <div>
          <label className="zp-label">Email</label>
          <input className="zp-input" type="email" required value={form.email} onChange={update('email')} placeholder="you@example.com" />
        </div>
        <div>
          <label className="zp-label">Phone number</label>
          <input className="zp-input" required value={form.phone_number} onChange={update('phone_number')} placeholder="+2348012345678" />
        </div>
        <div>
          <label className="zp-label">Password</label>
          <input className="zp-input" type="password" required value={form.password} onChange={update('password')} placeholder="At least 8 characters" />
          <p className="text-xs text-slate-500 mt-1.5">Needs an uppercase letter, a lowercase letter, and a digit.</p>
        </div>
        <div>
          <label className="zp-label">How should we send your verification code?</label>
          <div className="grid grid-cols-2 gap-3">
            {['email', 'sms'].map((ch) => (
              <button
                type="button"
                key={ch}
                onClick={() => setForm({ ...form, preferred_otp_channel: ch })}
                className={`rounded-lg px-4 py-3 text-sm font-medium border transition-colors ${
                  form.preferred_otp_channel === ch
                    ? 'border-gold-500 bg-gold-500/10 text-gold-400'
                    : 'border-ink-600 text-slate-400 hover:border-ink-500'
                }`}
              >
                {ch === 'email' ? 'Email' : 'SMS'}
              </button>
            ))}
          </div>
        </div>

        <button type="submit" disabled={loading} className="zp-btn-primary w-full mt-2">
          {loading ? 'Creating account…' : 'Continue'}
        </button>
      </form>

      <p className="text-center text-sm text-slate-500 mt-6">
        Already have an account? <Link to="/login" className="text-gold-400 hover:underline">Log in</Link>
      </p>
    </div>
  )
}
