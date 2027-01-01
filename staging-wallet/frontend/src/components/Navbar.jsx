import React, { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'

const linkClass = ({ isActive }) =>
  `px-3 py-2 rounded-lg text-sm font-medium transition-colors ${
    isActive ? 'bg-ink-700 text-gold-400' : 'text-slate-300 hover:text-white hover:bg-ink-800'
  }`

export default function Navbar() {
  const { isAuthenticated, profile, logout } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [menuOpen, setMenuOpen] = useState(false)
  const menuButton = useRef(null)
  useEffect(() => { setMenuOpen(false) }, [location.key])
  useEffect(() => {
    if (!menuOpen) return
    const close = (event) => {
      if (event.key === 'Escape') { setMenuOpen(false); menuButton.current?.focus() }
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [menuOpen])

  const handleLogout = async () => {
    await logout()
    setMenuOpen(false)
    navigate('/login')
  }

  const isAdmin = profile?.role === 'admin' || profile?.role === 'super_admin'
  const links = [['/dashboard','Dashboard'],['/transfer','Transfer'],['/deposit','Deposit'],
    ['/withdraw','Withdraw'],['/devices','Devices & Insurance'],['/transactions','History'],
    ...(isAdmin ? [['/admin','Admin']] : [])]
  const navigation = () => links.map(([path, label]) => <NavLink key={path} to={path} end={path === '/dashboard'}
    onClick={() => setMenuOpen(false)} className={linkClass}>{label}</NavLink>)

  return (
    <header className="border-b border-ink-700 bg-ink-950/80 backdrop-blur sticky top-0 z-40">
      <div className="max-w-6xl mx-auto px-4 sm:px-6 h-16 flex items-center justify-between">
        <Link to="/" className="flex items-center gap-2">
          <span className="w-8 h-8 rounded-lg bg-gold-500 text-ink-950 font-display font-bold flex items-center justify-center">Z</span>
          <span className="font-display text-lg text-white tracking-tight">ZionhiltPay</span>
        </Link>

        {isAuthenticated && (
          <nav aria-label="Main navigation" className="hidden xl:flex items-center gap-1">{navigation()}</nav>
        )}

        <div className="flex items-center gap-3">
          {isAuthenticated ? (
            <>
              <span className="hidden xl:block text-sm text-slate-400">
                {profile?.full_name?.split(' ')[0] || '…'}
              </span>
              <button onClick={handleLogout} className="hidden xl:inline-flex zp-btn-secondary !px-4 !py-2 text-sm">Log out</button>
              <button ref={menuButton} type="button" aria-expanded={menuOpen} aria-controls="mobile-navigation"
                aria-label={menuOpen ? 'Close navigation menu' : 'Open navigation menu'}
                onClick={() => setMenuOpen((open) => !open)} className="xl:hidden zp-btn-secondary min-h-[44px] min-w-[44px] gap-2 !px-3 !py-2">
                <svg aria-hidden="true" viewBox="0 0 24 24" className="w-5 h-5" fill="none" stroke="currentColor" strokeWidth="2">
                  {menuOpen ? <path d="m6 6 12 12M6 18 18 6" /> : <path d="M3 6h18M3 12h18M3 18h18" />}
                </svg><span className="text-sm">Menu</span>
              </button>
            </>
          ) : (
            <>
              <Link to="/login" className="zp-btn-ghost text-sm">Log in</Link>
              <Link to="/register" className="zp-btn-primary !px-4 !py-2 text-sm">Get started</Link>
            </>
          )}
        </div>
      </div>
      {isAuthenticated && menuOpen && <nav id="mobile-navigation" aria-label="Mobile navigation" className="xl:hidden border-t border-ink-700 max-h-[calc(100dvh-4rem)] overflow-y-auto px-4 py-3 flex flex-col gap-1">
        {navigation()}
        <button onClick={handleLogout} className="text-left px-3 py-3 text-sm text-slate-300 border-t border-ink-700 mt-2">Log out</button>
      </nav>}
    </header>
  )
}
