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
    const { updateHistoryProgress } = useHistoryStore.getState()
    const { cancelCheck, setError } = useCheckStore.getState()
    try {
      logger.info('StatusSection', 'Cancelling check ' + viewedSessionId)
      await api.cancelCheck(viewedSessionId)
      if (selectedCheckId) updateHistoryProgress(selectedCheckId, { status: 'cancelled' })
      if (viewedSessionId === sessionId) cancelCheck()
    } catch (error) {
      logger.error('StatusSection', 'Failed to cancel', error)
      // Still mark as cancelled since the check may have already finished
      if (selectedCheckId) updateHistoryProgress(selectedCheckId, { status: 'cancelled' })
      if (viewedSessionId === sessionId) cancelCheck()
      setError(error.response?.data?.detail || error.message || 'Failed to cancel')
    }
  }

  return { canCancel: !!viewedSessionId, cancel }
}
