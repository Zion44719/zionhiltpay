import React from 'react'
import { useParams } from 'react-router-dom'
import PaymentStatus from '../components/PaymentStatus.jsx'

export default function PaymentDetails() {
  const { paymentId } = useParams()
  return <PaymentStatus initial={{ payment_id: paymentId }} />
}
