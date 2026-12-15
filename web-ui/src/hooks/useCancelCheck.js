import { useCheckStore } from '../stores/useCheckStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import * as api from '../utils/api'
import { logger } from '../utils/logger'

/**
 * Cancel the running check that is open: the live session when it is the
 * current check, otherwise the session saved with the selected check.
 */
export default function useCancelCheck() {
  const currentCheckId = useCheckStore(s => s.currentCheckId)
  const sessionId = useCheckStore(s => s.sessionId)
  const selectedCheckId = useHistoryStore(s => s.selectedCheckId)
  const selectedSession = useHistoryStore(s => s.selectedCheck?.session_id)
  const viewedSessionId = selectedCheckId === currentCheckId ? sessionId : selectedSession

  const cancel = async () => {
    if (!viewedSessionId) return
    const { updateHistoryProgress, fetchHistory } = useHistoryStore.getState()
    try {
      logger.info('StatusSection', 'Cancelling check ' + viewedSessionId)
      const response = await api.cancelCheck(viewedSessionId)
      if (response?.data?.cancelled === false) {
        await fetchHistory()
        return
      }
      if (selectedCheckId) updateHistoryProgress(selectedCheckId, { status: 'cancelled' })
      const current = useCheckStore.getState()
      if (viewedSessionId === current.sessionId) current.cancelCheck()
    } catch (error) {
      logger.error('StatusSection', 'Failed to cancel', error)
      // The session may have just finished or the response may have been lost.
      // Neither case is authority to replace its terminal status locally.
      try {
        await fetchHistory()
      } catch (refreshError) {
        logger.warn('StatusSection', 'Could not refresh after a failed cancel', refreshError)
      }
    }
  }

  return { canCancel: !!viewedSessionId, cancel }
}
