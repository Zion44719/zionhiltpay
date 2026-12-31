import React from 'react'
import { Routes, Route } from 'react-router-dom'
import Navbar from './components/Navbar.jsx'
import { ProtectedRoute, AdminRoute } from './components/RouteGuards.jsx'

import Landing from './pages/Landing.jsx'
import Register from './pages/Register.jsx'
import VerifyOtp from './pages/VerifyOtp.jsx'
import Login from './pages/Login.jsx'
import SetPin from './pages/SetPin.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Transfer from './pages/Transfer.jsx'
import Deposit from './pages/Deposit.jsx'
import Withdraw from './pages/Withdraw.jsx'
import Transactions from './pages/Transactions.jsx'
import Devices from './pages/Devices.jsx'
import NotFound from './pages/NotFound.jsx'
import PaymentDetails from './pages/PaymentDetails.jsx'

import { AdminLayout } from './pages/admin/AdminOverview.jsx'
import AdminOverview from './pages/admin/AdminOverview.jsx'
import AdminUsers from './pages/admin/AdminUsers.jsx'
import AdminFraud from './pages/admin/AdminFraud.jsx'
import AdminClaims from './pages/admin/AdminClaims.jsx'
import AdminConfig from './pages/admin/AdminConfig.jsx'
import AdminPayments from './pages/admin/AdminPayments.jsx'

export default function App() {
  return (
    <div className="min-h-screen flex flex-col">
      {import.meta.env.VITE_DEPLOY_ENV === 'staging' && <div className="bg-amber-950 text-amber-200 text-center text-sm py-2">Staging · Test payments only · No real money</div>}
      <Navbar />
      <main className="flex-1">
        <Routes>
          <Route path="/" element={<Landing />} />
          <Route path="/register" element={<Register />} />
          <Route path="/verify-otp" element={<VerifyOtp />} />
          <Route path="/login" element={<Login />} />
          <Route path="/set-pin" element={<ProtectedRoute><SetPin /></ProtectedRoute>} />

          <Route path="/dashboard" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
          <Route path="/transfer" element={<ProtectedRoute><Transfer /></ProtectedRoute>} />
          <Route path="/deposit" element={<ProtectedRoute><Deposit /></ProtectedRoute>} />
          <Route path="/withdraw" element={<ProtectedRoute><Withdraw /></ProtectedRoute>} />
          <Route path="/transactions" element={<ProtectedRoute><Transactions /></ProtectedRoute>} />
          <Route path="/payments/:paymentId" element={<ProtectedRoute><PaymentDetails /></ProtectedRoute>} />
          <Route path="/devices" element={<ProtectedRoute><Devices /></ProtectedRoute>} />

          <Route path="/admin" element={<AdminRoute><AdminLayout /></AdminRoute>}>
            <Route index element={<AdminOverview />} />
            <Route path="users" element={<AdminUsers />} />
            <Route path="fraud" element={<AdminFraud />} />
            <Route path="claims" element={<AdminClaims />} />
            <Route path="config" element={<AdminConfig />} />
            <Route path="payments" element={<AdminPayments />} />
          </Route>

          <Route path="*" element={<NotFound />} />
        </Routes>
      </main>
      <footer className="border-t border-ink-700 py-6 text-center text-xs text-slate-600">
        ZionhiltPay — Powered by Zionhilt · Built on a real double-entry ledger
      </footer>
    </div>
  )
}
