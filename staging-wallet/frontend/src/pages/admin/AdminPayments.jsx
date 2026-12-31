import React, { useEffect, useState } from 'react'
import { paymentApi } from '../../services/endpoints'
import { apiErrorMessage } from '../../services/api'
import { formatNaira, formatDate } from '../../utils/format'
import { Alert, Loader } from '../../components/UI.jsx'

const localDate = (date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16)

export default function AdminPayments() {
  const [payments, setPayments] = useState([]), [reports, setReports] = useState([])
  const [runs, setRuns] = useState([]), [issues, setIssues] = useState([])
  const [error, setError] = useState(''), [message, setMessage] = useState('')
  const [loading, setLoading] = useState(true), [busy, setBusy] = useState(false)
  const [start, setStart] = useState(() => localDate(new Date(Date.now() - 7 * 86400000)))
  const [end, setEnd] = useState(() => localDate(new Date()))
  const [receipt, setReceipt] = useState(null), [bankReference, setBankReference] = useState('')
  const [cancellation, setCancellation] = useState(null), [cancelReason, setCancelReason] = useState('')

  async function load() {
    try {
      const [p, s, r, i] = await Promise.all([paymentApi.admin(), paymentApi.settlements(), paymentApi.runs(), paymentApi.issues()])
      setPayments(p.data); setReports(s.data); setRuns(r.data); setIssues(i.data)
    } catch (err) { setError(apiErrorMessage(err)) } finally { setLoading(false) }
  }
  useEffect(() => { load(); const timer = setInterval(load, 15000); return () => clearInterval(timer) }, [])

  async function act(action, success) {
    setError(''); setMessage(''); setBusy(true)
    try { await action(); setMessage(success); await load() } catch (err) { setError(apiErrorMessage(err)) } finally { setBusy(false) }
  }
  return <div className="space-y-8">
    <Alert type="error">{error}</Alert><Alert type="success">{message}</Alert>
    <div className="flex justify-between items-center"><h2 className="text-xl text-white">Payments &amp; settlements</h2>
      <button className="zp-btn-secondary" onClick={load}>Refresh</button></div>
    <form className="zp-card p-5 flex flex-wrap items-end gap-4" onSubmit={(e) => { e.preventDefault(); act(() => paymentApi.reconcile({ start_at: new Date(start).toISOString(), end_at: new Date(end).toISOString() }), 'Reconciliation queued for the payment worker.') }}>
      <div><label className="zp-label">From (local time)</label><input required type="datetime-local" className="zp-input" value={start} onChange={(e) => setStart(e.target.value)} /></div>
      <div><label className="zp-label">To (local time)</label><input required type="datetime-local" className="zp-input" value={end} onChange={(e) => setEnd(e.target.value)} /></div>
      <button disabled={busy} className="zp-btn-primary">Reconcile date range</button>
    </form>
    {loading ? <Loader /> : <>
      <div className="zp-card p-5 overflow-x-auto"><h3 className="text-white mb-4">Recent payments</h3>
        <table className="w-full text-sm text-left"><thead className="text-slate-500"><tr><th>Reference</th><th>Amount</th><th>Status</th><th>Reserved</th><th>Action</th></tr></thead>
          <tbody>{payments.map((p) => <tr key={p.payment_id} className="border-t border-ink-700">
            <td className="py-3 pr-4"><p className="text-slate-200">{p.reference}</p><p className="text-xs text-slate-500 break-all">{p.provider_reference}</p><p className="text-xs text-slate-500">Customer {p.user_id}</p></td>
            <td className="pr-4 whitespace-nowrap">{formatNaira(p.amount)}</td><td className="pr-4"><p>{p.payment_status}</p><p className="text-xs text-red-300">{p.last_error}</p></td>
            <td className="pr-4 whitespace-nowrap">{formatNaira(p.reserved_amount)}</td><td>
              {!['cancelled', 'cancel_requested'].includes(p.payment_status) && <button className="zp-btn-secondary text-xs" disabled={busy} onClick={() => act(() => paymentApi.retry(p.payment_id), 'Provider verification queued. No new payment reference was created.')}>Verify again</button>}
              {p.can_cancel && <button className="zp-btn-secondary text-xs mt-2" disabled={busy} onClick={() => { setCancellation(p); setCancelReason('') }}>Cancel blocked withdrawal</button>}
            </td>
          </tr>)}</tbody></table>{!payments.length && <p className="text-slate-500 text-sm">No provider payments yet.</p>}
      </div>
      {cancellation && <form className="zp-card p-5 space-y-4" onSubmit={(e) => { e.preventDefault(); act(async () => { await paymentApi.cancel(cancellation.payment_id, cancelReason); setCancellation(null) }, 'Cancellation queued. Funds remain reserved until the worker verifies that no transfer exists.') }}>
        <p className="text-white">Cancel {cancellation.reference} and release {formatNaira(cancellation.reserved_amount)} after provider verification</p>
        <label className="zp-label">Reason</label><input required minLength={5} maxLength={500} className="zp-input" value={cancelReason} onChange={(e) => setCancelReason(e.target.value)} />
        <div className="flex gap-3"><button disabled={busy} className="zp-btn-primary">Request cancellation</button><button type="button" className="zp-btn-secondary" onClick={() => setCancellation(null)}>Keep withdrawal</button></div>
      </form>}
      <div className="zp-card p-5"><h3 className="text-white mb-4">Settlement reports</h3>
        <p className="text-sm text-slate-400 mb-4">A matched provider report is separate from receiving money in the bank. Record a receipt only after checking the bank statement.</p>
        {reports.map((r) => <div key={r.id} className="border-t border-ink-700 py-4">
          <p className="text-slate-200">Settlement {r.provider_id} · {r.status} · net {formatNaira(r.net_minor / 100)}</p>
          <p className="text-xs text-slate-500">Gross {formatNaira(r.gross_minor / 100)} · fees {formatNaira(r.fees_minor / 100)} · matched {r.matched_count}/{r.item_count}</p>
          {r.discrepancies.map((d, n) => <p key={n} className="text-xs text-red-300 mt-1">{d.code}{d.reference ? ` · ${d.reference}` : ''}</p>)}
          {r.bank_transaction_id ? <p className="text-teal-300 text-sm mt-2">Bank receipt recorded · {r.bank_reference}</p> : r.status === 'matched' && <button className="zp-btn-secondary mt-3" onClick={() => { setReceipt(r); setBankReference('') }}>Record bank receipt</button>}
        </div>)}{!reports.length && <p className="text-slate-500 text-sm">No settlement reports yet.</p>}
      </div>
      {receipt && <form className="zp-card p-5 space-y-4" onSubmit={(e) => { e.preventDefault(); act(async () => { await paymentApi.bankReceipt(receipt.id, { amount_minor: receipt.net_minor, bank_reference: bankReference }); setReceipt(null) }, 'Bank receipt recorded.') }}>
        <p className="text-white">Confirm bank receipt of {formatNaira(receipt.net_minor / 100)}</p>
        <label className="zp-label">Bank statement reference</label><input required minLength={5} maxLength={120} className="zp-input" value={bankReference} onChange={(e) => setBankReference(e.target.value)} />
        <div className="flex gap-3"><button disabled={busy} className="zp-btn-primary">Record confirmed receipt</button><button type="button" className="zp-btn-secondary" onClick={() => setReceipt(null)}>Cancel</button></div>
      </form>}
      <div className="zp-card p-5"><h3 className="text-white mb-4">Reconciliation runs</h3>{runs.map((r) => <p key={r.id} className="text-sm text-slate-400 py-2">{formatDate(r.start_at)} → {formatDate(r.end_at)} · {r.status} · {r.report_count} reports {r.last_error && `· ${r.last_error}`}</p>)}</div>
      <div className="zp-card p-5"><h3 className="text-white mb-4">Review notices</h3>{issues.map((i) => <p key={i.id} className="text-sm text-slate-400 py-2">{formatDate(i.created_at)} · {i.code}{i.payment_id && ` · ${i.payment_id}`}</p>)}{!issues.length && <p className="text-slate-500 text-sm">No notices.</p>}</div>
    </>}
  </div>
}
