import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { walletApi } from '../services/endpoints'
import { apiErrorMessage } from '../services/api'
import { outcomeUncertain } from '../utils/paymentReview'

export default function usePaymentReview(operation) {
  const location = useLocation()
  const navigate = useNavigate()
  const [quote, setQuote] = useState(null)
  const [payload, setPayload] = useState(null)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  const [pinError, setPinError] = useState('')
  const [reviewing, setReviewing] = useState(false)
  const [busy, setBusy] = useState(false)
  const [uncertain, setUncertain] = useState(false)
  const [stale, setStale] = useState(false)
  const submitting = useRef(false)
  const requestVersion = useRef(0)
  const step = location.state?.paymentStep || 'details'
  const path = location.pathname + location.search
  const go = (paymentStep, replace = false) => navigate(path, { replace, state: { ...location.state, paymentStep } })
  const returnToReview = () => operation === 'deposit' ? go('review', true) : navigate(-1)

  useEffect(() => () => { requestVersion.current++ }, [])
  useEffect(() => {
    if (result) return
    if ((busy || uncertain) && step !== (operation === 'deposit' ? 'review' : 'pin')) {
      go(operation === 'deposit' ? 'review' : 'pin', true)
    } else if (!busy && !uncertain && step !== 'details' && !quote) go('details', true)
  }, [step, quote, result, busy, uncertain])
  useEffect(() => {
    if (!busy && !uncertain) return
    const warn = (event) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy, uncertain])

  const review = async (details, replace = false) => {
    if (reviewing || submitting.current || uncertain) return
    const version = ++requestVersion.current
    setError(''); setReviewing(true)
    try {
      const { data } = await walletApi.quote({ operation, ...details })
      if (version !== requestVersion.current) return
      setPayload({ ...details }); setQuote(data); setStale(false); setPinError('')
      go('review', replace)
    } catch (err) { if (version === requestVersion.current) setError(apiErrorMessage(err)) }
    finally { if (version === requestVersion.current) setReviewing(false) }
  }

  const submit = async (pin) => {
    if (submitting.current || !quote || !payload) return
    if (!uncertain && (stale || Date.parse(quote.expires_at) <= Date.now())) {
      setError('This quote has expired. Refresh the review before confirming.')
      setStale(true); returnToReview(); return
    }
    submitting.current = true; setBusy(true); setPinError(''); setError('')
    try {
      const { data } = await walletApi[operation]({ ...payload, quote_token: quote.quote_token,
        ...(operation !== 'deposit' ? { pin } : {}) })
      setUncertain(false); setResult(data)
    } catch (err) {
      const unknown = outcomeUncertain(err)
      setUncertain(unknown)
      if (err?.response?.status === 409 && !unknown && /quote|fees|review/i.test(apiErrorMessage(err))) {
        setStale(true); setError(apiErrorMessage(err)); returnToReview()
      } else {
        setPinError(apiErrorMessage(err)); setError(apiErrorMessage(err))
      }
    } finally { submitting.current = false; setBusy(false) }
  }

  return { step, quote, payload, result, error, setError, pinError, reviewing, busy, uncertain, stale, review, submit,
    refresh: () => review(payload, true),
    authorize: () => operation === 'deposit' ? submit() : go('pin'),
    back: () => { if (!submitting.current && !uncertain) navigate(-1) },
    edit: () => { if (!submitting.current && !uncertain) { setQuote(null); setError(''); navigate(-1) } },
    startNew: () => { setResult(null); setQuote(null); setPayload(null); setError(''); setPinError(''); go('details', true) },
  }
}
