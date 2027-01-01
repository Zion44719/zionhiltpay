import React from 'react'
import { Link } from 'react-router-dom'
import { formatNaira, formatDate } from '../utils/format'

export default function PaymentReceipt({ payment, operation, destination, onNew }) {
  return <div className="max-w-md mx-auto px-4 sm:px-6 py-12">
    <h1 className="font-display text-2xl text-white mb-5">{operation === 'transfer' ? 'Transfer complete' : operation === 'deposit' ? 'Wallet funded' : 'Withdrawal recorded'}</h1>
    <div className="zp-card p-6 space-y-3 text-sm">
      {destination && <p className="text-white">{destination.name}</p>}
      <p>Amount: {formatNaira(payment.amount)}</p>
      <p>Fee: {formatNaira(payment.fee_amount)}</p>
      <p className="font-semibold text-white">{operation === 'deposit' ? 'Wallet credit' : 'Total wallet debit'}: {formatNaira(Number(payment.amount) + (operation === 'deposit' ? 0 : Number(payment.fee_amount)))}</p>
      <p className="break-all font-mono text-xs">{payment.reference}</p>
      <p>{formatDate(payment.created_at)} · {payment.status}</p>
    </div>
    <div className="flex flex-wrap gap-3 mt-5"><button className="zp-btn-secondary" onClick={onNew}>Start another</button><Link className="zp-btn-primary" to="/dashboard">Dashboard</Link><Link className="zp-btn-ghost" to="/transactions">History</Link></div>
  </div>
}
