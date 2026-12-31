import React from 'react'
import { Link, NavLink, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'

const linkClass = ({ isActive }) =>
  `px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
    isActive ? 'bg-ink-700 text-gold-400' : 'text-slate-300 hover:text-white hover:bg-ink-800'
  }`

export default function Navbar() {
  const { isAuthenticated, profile, logout } = useAuth()
  const navigate = useNavigate()

  const handleLogout = async () => {
    await logout()
    navigate('/login')
  }

  const isAdmin = profile?.role === 'admin' || profile?.role === 'super_admin'

  return (
    <header className="border-b border-ink-700 bg-ink-950/80 backdrop-blur sticky top-0 z-40">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
        <Link to="/" className="flex items-center gap-2">
          <span className="w-8 h-8 rounded-lg bg-gold-500 text-ink-950 font-display font-bold flex items-center justify-center">Z</span>
          <span className="font-display text-lg text-white tracking-tight">ZionhiltPay</span>
        </Link>

        {isAuthenticated && (
          <nav className="hidden md:flex items-center gap-1">
            <NavLink to="/dashboard" className={linkClass} end>Dashboard</NavLink>
            <NavLink to="/transfer" className={linkClass}>Transfer</NavLink>
            <NavLink to="/deposit" className={linkClass}>Deposit</NavLink>
            <NavLink to="/withdraw" className={linkClass}>Withdraw</NavLink>
            <NavLink to="/devices" className={linkClass}>Devices &amp; Insurance</NavLink>
            <NavLink to="/transactions" className={linkClass}>History</NavLink>
            {isAdmin && <NavLink to="/admin" className={linkClass}>Admin</NavLink>}
          </nav>
        )}

        <div className="flex items-center gap-3">
          {isAuthenticated ? (
            <>
              <span className="hidden sm:block text-sm text-slate-400">
                {profile?.full_name?.split(' ')[0] || '…'}
              </span>
              <button onClick={handleLogout} className="zp-btn-secondary !px-4 !py-2 text-sm">Log out</button>
            </>
          ) : (
            <>
              <Link to="/login" className="zp-btn-ghost text-sm">Log in</Link>
              <Link to="/register" className="zp-btn-primary !px-4 !py-2 text-sm">Get started</Link>
            </>
          )}
        </div>
      </div>
    </header>
  )
}
