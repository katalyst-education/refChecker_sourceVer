import { useEffect, useState } from 'react'
import { cancelReferenceSearch, databaseCredentials, getReferenceReextractions, startReferenceReextraction } from '../utils/api'
import { useHistoryStore } from '../stores/useHistoryStore'
import { referenceSearchKey, useReferenceSearchStore } from '../stores/useReferenceSearchStore'
import { getReviewList } from '../utils/referenceStatus'
import { savedCheckLlm } from '../utils/savedCheckLlm'

/**
 * Re-extract the error and unverified references of one check: start, cancel,
 * recover the running operation after a reload and list previous runs. The
 * references a cancelled check never checked ("pending") are open as well:
 * the same operation gives them their first check. Those of an unfinished
 * check are still to come and do not count.
 */
export default function useReferenceReextraction({ checkId, references, finished = true }) {
  const operation = useReferenceSearchStore(s => s.operations[referenceSearchKey(checkId, 'check:reextract-errors')])
  const register = useReferenceSearchStore(s => s.register)
  const [starting, setStarting] = useState(false)
  const [error, setError] = useState('')
  const [recovering, setRecovering] = useState(true)
  const [recoveryError, setRecoveryError] = useState('')
  const [recoveryAttempt, setRecoveryAttempt] = useState(0)
  const [recentRuns, setRecentRuns] = useState([])
  const open = finished ? ['error', 'unverified', 'pending'] : ['error', 'unverified']
  const count = (references || []).filter(ref =>
    getReviewList(ref) === 'automated' && open.includes(ref.status)
  ).length
  const active = ['queued', 'running', 'cancelling'].includes(operation?.status)
  const progress = operation?.progress || operation || {}
  const failures = progress.failures || []
  const previousRuns = recentRuns.filter(run => run.operation_id !== operation?.operation_id
    && ['completed', 'cancelled', 'error'].includes(run.status))

  useEffect(() => {
    if (!checkId || checkId < 1) return
    let disposed = false
    setRecovering(true)
    setRecoveryError('')
    getReferenceReextractions(checkId).then(response => {
      if (disposed) return
      const runs = response.data?.operations || []
      setRecentRuns(runs)
      const latest = runs.find(run => ['queued', 'running', 'cancelling'].includes(run.status)) || runs[0]
      if (latest) register(latest)
    }).catch(e => {
      if (!disposed) setRecoveryError(e?.response?.data?.detail || 'Could not restore re-extraction status. Retry to reconnect.')
    }).finally(() => { if (!disposed) setRecovering(false) })
    return () => { disposed = true }
  }, [checkId, register, recoveryAttempt])

  useEffect(() => {
    if (['completed', 'cancelled', 'error'].includes(operation?.status)) {
      setRecoveryAttempt(value => value + 1)
    }
  }, [operation?.operation_id, operation?.status])

  useEffect(() => {
    if (!recoveryError) return
    const timer = setTimeout(() => setRecoveryAttempt(value => value + 1), 5000)
    return () => clearTimeout(timer)
  }, [recoveryError])

  const start = async () => {
    setStarting(true)
    setError('')
    try {
      const { selectedCheck, history } = useHistoryStore.getState()
      const check = [selectedCheck, ...history].find(item => item?.id === checkId)
      const response = await startReferenceReextraction(checkId, { ...savedCheckLlm(check), ...databaseCredentials() })
      register(response.data)
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || 'Could not start re-extraction.')
    } finally {
      setStarting(false)
    }
  }
  const cancel = async () => {
    try {
      await cancelReferenceSearch(operation.operation_id)
      register({ ...operation, status: 'cancelling' })
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || 'Could not cancel re-extraction.')
    }
  }

  return {
    count, active, operation, progress, failures, previousRuns, starting, error,
    recovering, recoveryError, retry: () => setRecoveryAttempt(value => value + 1), start, cancel,
  }
}
