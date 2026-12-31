import React, { useEffect, useState } from 'react'
import { NavLink, Outlet } from 'react-router-dom'
import { adminApi } from '../../services/endpoints'
import { apiErrorMessage } from '../../services/api'
import { formatNaira } from '../../utils/format'
import { StatCard, Loader, Alert } from '../../components/UI.jsx'

const tabClass = ({ isActive }) =>
  `px-3 py-2 rounded-lg text-sm font-medium ${isActive ? 'bg-ink-700 text-gold-400' : 'text-slate-400 hover:text-white'}`

export function AdminLayout() {
  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10">
      <h1 className="font-display text-2xl sm:text-3xl text-white mb-1">Admin</h1>
      <p className="text-slate-400 text-sm mb-6">Platform operations, fraud review, and insurance claims.</p>
      <nav className="flex gap-1 mb-8 border-b border-ink-700 pb-2 overflow-x-auto">
        <NavLink to="/admin" end className={tabClass}>Overview</NavLink>
        <NavLink to="/admin/users" className={tabClass}>Users</NavLink>
        <NavLink to="/admin/fraud" className={tabClass}>Fraud flags</NavLink>
        <NavLink to="/admin/claims" className={tabClass}>Insurance claims</NavLink>
        <NavLink to="/admin/payments" className={tabClass}>Payments</NavLink>
        <NavLink to="/admin/config" className={tabClass}>Config</NavLink>
      </nav>
      <Outlet />
    </div>
  )
}

export default function AdminOverview() {
  const [stats, setStats] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let mounted = true
    adminApi.stats()
      .then(({ data }) => mounted && setStats(data))
      .catch((err) => mounted && setError(apiErrorMessage(err)))
      .finally(() => mounted && setLoading(false))
    return () => { mounted = false }
  }, [])

  if (loading) return <Loader />

  return (
    <div>
      <Alert type="error">{error}</Alert>
      {stats && (
        <div className="grid sm:grid-cols-3 gap-4">
          <StatCard label="Total users" value={stats.total_users} />
          <StatCard label="Active users" value={stats.active_users} accent="teal" />
          <StatCard label="Frozen users" value={stats.frozen_users} accent="red" />
          <StatCard label="Total wallet balance" value={formatNaira(stats.total_wallet_balance)} />
          <StatCard label="Reward pool liability" value={formatNaira(stats.total_reward_pool_liability)} accent="teal" />
          <StatCard label="Insurance pool liability" value={formatNaira(stats.total_insurance_pool_liability)} accent="teal" />
          <StatCard label="Platform revenue" value={formatNaira(stats.platform_revenue_balance)} />
          <StatCard label="Transactions total" value={stats.total_transactions} />
          <StatCard label="Transactions today" value={stats.transactions_today} />
          <StatCard label="Open fraud flags" value={stats.open_fraud_flags} accent="red" />
          <StatCard label="Pending claims" value={stats.pending_claims} accent="red" />
        </div>
      )}
    </div>
  )
}
