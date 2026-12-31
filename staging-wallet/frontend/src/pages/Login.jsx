import React, { useState } from 'react'
import { useNavigate, useLocation, Link } from 'react-router-dom'
import { authApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { useAuth } from '../context/AuthContext.jsx'
import { Alert } from '../components/UI.jsx'

export default function Login() {
  const navigate = useNavigate()
  const location = useLocation()
  const { login } = useAuth()

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)

  const justVerified = location.state?.justVerified

  const submit = async (e) => {
    e.preventDefault()
    setError('')
    setLoading(true)
    try {
      const { data } = await authApi.login({ email, password })
      login(data)
      if (!data.pin_set) {
        navigate('/set-pin')
      } else {
        const dest = location.state?.from?.pathname || '/dashboard'
        navigate(dest)
      }
    } catch (err) {
      const detail = err?.response?.data?.detail
      if (detail?.code === 'verification_required') {
        navigate('/verify-otp', { state: detail })
        return
      }
      setError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="max-w-md mx-auto px-4 sm:px-6 py-16">
      <h1 className="font-display text-3xl text-white mb-2">Welcome back</h1>
      <p className="text-slate-400 text-sm mb-8">Log in to your ZionhiltPay wallet.</p>

      {justVerified && <Alert type="success">Account verified — you can log in now.</Alert>}
      <Alert type="error">{error}</Alert>

      <form onSubmit={submit} className="zp-card p-6 space-y-4">
        <div>
          <label className="zp-label" htmlFor="login-identifier">Email or username</label>
          <input id="login-identifier" className="zp-input" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com or ada_lovelace" />
        </div>
        <div>
          <label className="zp-label">Password</label>
          <input className="zp-input" type="password" required value={password} onChange={(e) => setPassword(e.target.value)} placeholder="••••••••" />
        </div>
        <button type="submit" disabled={loading} className="zp-btn-primary w-full">
          {loading ? 'Logging in…' : 'Log in'}
        </button>
      </form>

      <p className="text-center text-sm text-slate-500 mt-6">
        New to ZionhiltPay? <Link to="/register" className="text-gold-400 hover:underline">Create an account</Link>
      </p>
    </div>
  )
}
