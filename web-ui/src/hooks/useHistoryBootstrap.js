import { useEffect } from 'react'
import { useAuthStore } from '../stores/useAuthStore'
import { useConfigStore } from '../stores/useConfigStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import { logger } from '../utils/logger'

/**
 * Loads LLM configs and history once auth is settled (formerly done by the
 * history sidebar) and refreshes history every 5 s while a check runs, so
 * rows whose WebSocket dropped still finish and the open check is hydrated.
 */
export function useHistoryBootstrap() {
  const isAuthLoading = useAuthStore(state => state.isLoading)
  const fetchConfigs = useConfigStore(state => state.fetchConfigs)
  const initializeWithPlaceholder = useHistoryStore(state => state.initializeWithPlaceholder)
  const fetchHistory = useHistoryStore(state => state.fetchHistory)
  const hasInProgress = useHistoryStore(state => state.history.some(item => item.status === 'in_progress'))

  useEffect(() => {
    if (isAuthLoading) return
    logger.info('App', 'Loading configs and history')
    fetchConfigs()
    initializeWithPlaceholder()
  }, [fetchConfigs, initializeWithPlaceholder, isAuthLoading])

  useEffect(() => {
    if (!hasInProgress) return undefined
    const interval = setInterval(() => fetchHistory(), 5000)
    return () => clearInterval(interval)
  }, [hasInProgress, fetchHistory])
}
