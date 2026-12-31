import React, { useEffect, useState } from 'react'
import { adminApi } from '../../services/endpoints'
import { apiErrorMessage } from '../../services/api'
import { formatDate } from '../../utils/format'
import { Loader, Alert } from '../../components/UI.jsx'

export default function AdminUsers() {
  const [users, setUsers] = useState([])
  const [q, setQ] = useState('')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const [freezeTarget, setFreezeTarget] = useState(null)
  const [reason, setReason] = useState('')

  const load = async (query = '') => {
    setLoading(true)
    setError('')
    try {
      const { data } = await adminApi.users({ q: query || undefined })
      setUsers(data)
    } catch (err) {
      setError(apiErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { load() }, [])

  const search = (e) => {
    e.preventDefault()
    load(q)
  }

  const doFreeze = async () => {
    try {
      await adminApi.freeze(freezeTarget, reason || 'No reason provided')
      setSuccess('Account frozen.')
      setFreezeTarget(null)
      setReason('')
      load(q)
    } catch (err) {
      setError(apiErrorMessage(err))
    }
  }

  const doUnfreeze = async (id) => {
    try {
      await adminApi.unfreeze(id)
      setSuccess('Account unfrozen.')
      load(q)
    } catch (err) {
      setError(apiErrorMessage(err))
    }
  }

  return (
    <div>
      <Alert type="error">{error}</Alert>
      <Alert type="success">{success}</Alert>

      <form onSubmit={search} className="flex gap-2 mb-5">
        <input className="zp-input" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name, email, or phone" />
        <button className="zp-btn-secondary shrink-0">Search</button>
      </form>

      {loading ? <Loader /> : (
        <div className="zp-card divide-y divide-ink-700/60 overflow-hidden">
          {users.map((u) => (
            <div key={u.id} className="p-4 flex items-center justify-between gap-4">
              <div className="min-w-0">
                <p className="text-sm text-slate-100 truncate">{u.full_name} <span className="text-xs text-slate-500">· {u.role}</span></p>
                <p className="text-xs text-slate-500 truncate">{u.email} · {u.phone_number}</p>
                <p className="text-xs text-slate-600">Joined {formatDate(u.created_at)}</p>
              </div>
              <div className="shrink-0 flex items-center gap-2">
                {u.is_frozen ? (
                  <>
                    <span className="zp-pill text-red-300 border-red-500/40 bg-red-500/10">Frozen</span>
                    <button onClick={() => doUnfreeze(u.id)} className="zp-btn-secondary !py-1.5 !px-3 text-xs">Unfreeze</button>
                  </>
                ) : (
                  <button onClick={() => setFreezeTarget(u.id)} className="zp-btn-secondary !py-1.5 !px-3 text-xs">Freeze</button>
                )}
              </div>
            </div>
          ))}
          {users.length === 0 && <p className="text-sm text-slate-500 p-8 text-center">No users found.</p>}
        </div>
      )}

      {freezeTarget && (
        <div className="fixed inset-0 bg-black/70 backdrop-blur-sm z-50 flex items-center justify-center px-4">
          <div className="zp-card w-full max-w-sm p-6">
            <h3 className="font-display text-lg text-white mb-3">Freeze account</h3>
            <input className="zp-input mb-4" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Reason for freezing" />
            <div className="flex gap-3">
              <button onClick={() => setFreezeTarget(null)} className="zp-btn-secondary flex-1">Cancel</button>
              <button onClick={doFreeze} className="zp-btn-primary flex-1">Freeze account</button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
