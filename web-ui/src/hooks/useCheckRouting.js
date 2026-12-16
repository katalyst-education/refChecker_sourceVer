import { useEffect } from 'react'
import { useHistoryStore } from '../stores/useHistoryStore'
import { checkIdFromPath } from '../utils/checkRoute'

const isCheckPath = path => path === '/check' || path.startsWith('/check/')
const routeBatch = () => window.history.state?.refcheckerBatchId ?? null

function writeRoute(pathname, batchId = null, { replace = false } = {}) {
  if (window.location.pathname === pathname && routeBatch() === batchId) return
  const url = pathname + window.location.search + window.location.hash
  const state = { refcheckerBatchId: batchId }
  if (replace) window.history.replaceState({ ...window.history.state, ...state }, '', url)
  else window.history.pushState(state, '', url)
}

export function useCheckRouting(enabled, showCheckWorkspace) {
  useEffect(() => {
    if (!enabled) return

    const store = useHistoryStore
    let restoring = false
    const restoreLocation = () => {
      const pathname = window.location.pathname
      const id = checkIdFromPath(pathname)
      const batchId = routeBatch()
      if (id === null && isCheckPath(pathname)) writeRoute('/', null, { replace: true })
      // Selection changes synchronously. Do not push another entry while
      // restoring it; the store handles any later/out-of-order responses.
      restoring = true
      try {
        showCheckWorkspace()
        const { selectBatch, selectCheck } = store.getState()
        if (pathname === '/' && batchId) void selectBatch(batchId)
        else void selectCheck(id ?? -1, { verifyAccess: true, batchId })
      } finally {
        restoring = false
      }
    }

    const unsubscribe = store.subscribe((state, previous) => {
      const id = state.selectedCheckId
      const batchId = state.selectedBatchId
      if (restoring || (id === previous.selectedCheckId && batchId === previous.selectedBatchId)) return
      if (Number.isSafeInteger(id) && id > 0) {
        writeRoute('/check/' + id, batchId, { replace: id === previous.selectedCheckId })
        if (id !== previous.selectedCheckId) showCheckWorkspace()
      } else if (batchId || routeBatch() || isCheckPath(window.location.pathname)) {
        // Batches remain at '/', but get their own browser-history entry.
        writeRoute('/', batchId)
      }
    })

    const { selectedCheckId, selectedBatchId } = store.getState()
    if (isCheckPath(window.location.pathname) || routeBatch() || selectedCheckId > 0 || selectedBatchId != null) {
      restoreLocation()
    }
    window.addEventListener('popstate', restoreLocation)
    return () => {
      unsubscribe()
      window.removeEventListener('popstate', restoreLocation)
    }
  }, [enabled, showCheckWorkspace])
}
