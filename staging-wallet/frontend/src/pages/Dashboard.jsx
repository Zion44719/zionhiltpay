import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { walletApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { formatNaira } from '../utils/format'
import { StatCard, TransactionRow, Loader, Alert } from '../components/UI.jsx'
import { useAuth } from '../context/AuthContext.jsx'

export default function Dashboard() {
  const { profile } = useAuth()
  const [balance, setBalance] = useState(null)
  const [txns, setTxns] = useState([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    let mounted = true
    async function load() {
      setLoading(true)
      setError('')
      try {
        const [balRes, txnRes] = await Promise.all([
          walletApi.balance(),
          walletApi.transactions(1, 6),
        ])
        if (!mounted) return
        setBalance(balRes.data)
        setTxns(txnRes.data.items)
      } catch (err) {
        if (mounted) setError(apiErrorMessage(err))
      } finally {
        if (mounted) setLoading(false)
      }
    }
    load()
    return () => { mounted = false }
  }, [])

  return (
    <div className="max-w-6xl mx-auto px-4 sm:px-6 py-10">
      <h1 className="font-display text-2xl sm:text-3xl text-white mb-1">
        Welcome{profile?.full_name ? `, ${profile.full_name.split(' ')[0]}` : ''}
      </h1>
      <p className="text-slate-400 text-sm mb-8">Here's where things stand today.</p>
      {profile?.account_number && <div className="zp-card p-4 mb-6 text-sm space-y-1">
        {profile.username && <p className="text-gold-400">@{profile.username}</p>}
        <p className="text-slate-200">Wallet number: <span className="font-mono">{profile.account_number}</span></p>
        <p className="text-slate-400">Internal wallet identifier · Identity: {profile.kyc_status === 'submitted' ? 'Submitted — awaiting verification' : profile.kyc_status === 'verified' ? 'Verified' : 'Not verified'}</p>
        {profile.id_number_last4 && <p className="text-slate-400">ID ending in {profile.id_number_last4}</p>}
      </div>}

      <Alert type="error">{error}</Alert>

      {loading ? (
        <Loader label="Loading your wallet…" />
      ) : (
        <>
          <div className="grid sm:grid-cols-3 gap-4 mb-6">
            <StatCard label="Available wallet balance" value={formatNaira(balance?.wallet_balance)} accent="gold"
              sub={balance?.reserved_balance > 0 ? `${formatNaira(balance.reserved_balance)} reserved for withdrawals` : undefined} />
            <StatCard label="Reward balance" value={formatNaira(balance?.reward_balance)} accent="teal" sub="Cashback earned on every transaction" />
            <StatCard label="Device insurance pool" value={formatNaira(balance?.insurance_balance)} accent="teal" sub="Builds up automatically — claimable if a device is lost, stolen, or damaged" />
          </div>

          <div className="flex flex-wrap gap-3 mb-10">
            <Link to="/transfer" className="zp-btn-primary">Send money</Link>
            <Link to="/deposit" className="zp-btn-secondary">Fund wallet</Link>
            <Link to="/withdraw" className="zp-btn-secondary">Withdraw to bank</Link>
            <Link to="/devices" className="zp-btn-secondary">Register a device</Link>
            <Link to="/set-pin" className="zp-btn-secondary">{profile?.pin_set ? 'Change PIN' : 'Set PIN'}</Link>
          </div>

          <div className="zp-card p-5 sm:p-6">
            <div className="flex items-center justify-between mb-2">
              <h2 className="font-display text-lg text-white">Recent activity</h2>
              <Link to="/transactions" className="text-sm text-gold-400 hover:underline">View all</Link>
            </div>
            {txns.length === 0 ? (
              <p className="text-sm text-slate-500 py-8 text-center">No transactions yet. Fund your wallet to get started.</p>
            ) : (
              <div>
                {txns.map((t) => <TransactionRow key={t.id} txn={t} />)}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}
