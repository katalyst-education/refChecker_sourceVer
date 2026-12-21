import { useState } from 'react'
import { useCheckStore } from '../stores/useCheckStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import * as api from '../utils/api'
import { logger } from '../utils/logger'

/**
 * Cancel the running check that is open: the live session when it is the
 * current check, otherwise the session saved with the selected check.
 */
export default function useCancelCheck() {
  const [cancelFailed, setCancelFailed] = useState(false)
  const currentCheckId = useCheckStore(s => s.currentCheckId)
  const sessionId = useCheckStore(s => s.sessionId)
  const selectedCheckId = useHistoryStore(s => s.selectedCheckId)
  const selectedSession = useHistoryStore(s => s.selectedCheck?.session_id)
  const viewedSessionId = selectedCheckId === currentCheckId ? sessionId : selectedSession

  const cancel = async () => {
    if (!viewedSessionId) return
    setCancelFailed(false)
    const { updateHistoryProgress, fetchHistory } = useHistoryStore.getState()
    const refresh = async () => {
      try {
        await fetchHistory()
      } catch (error) {
        logger.warn('StatusSection', 'Could not refresh after a cancel attempt', error)
      }
    }

    let response
    try {
      logger.info('StatusSection', 'Cancelling check ' + viewedSessionId)
      response = await api.cancelCheck(viewedSessionId)
    } catch (error) {
      logger.error('StatusSection', 'Failed to cancel', error)
      // The session may have just finished or the response may have been lost.
      // Neither case is authority to replace its terminal status locally.
      setCancelFailed(true)
      await refresh()
      return
    }
    if (response?.data?.cancelled === false) {
      await refresh()
      return
    }
    if (selectedCheckId) updateHistoryProgress(selectedCheckId, { status: 'cancelled' })
    const current = useCheckStore.getState()
    if (viewedSessionId === current.sessionId) current.cancelCheck()
  }

  return { canCancel: !!viewedSessionId, cancel, cancelFailed }
}
