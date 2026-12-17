import { useEffect } from 'react'
import { useHistoryStore } from '../stores/useHistoryStore'
import { checkIdFromPath } from '../utils/checkRoute'

const isCheckPath = path => path === '/check' || path.startsWith('/check/')
const routeBatch = () => window.history.state?.refcheckerBatchId ?? null
// Keep an unconfirmed candidate in this check's entry for Back/Forward;
// the store exposes it to the UI only after verifying membership.
const selectionBatch = ({ selectedBatchId, selectedCheckId, detailBatchCandidate }) =>
  selectedBatchId ?? (detailBatchCandidate?.checkId === selectedCheckId ? detailBatchCandidate?.batchId : null)

function writeRoute(pathname, batchId = null, { replace = false } = {}) {
  if (window.location.pathname === pathname && routeBatch() === batchId) return
  const url = pathname + window.location.search + window.location.hash
  const state = { refcheckerBatchId: batchId }
  if (replace) window.history.replaceState({ ...window.history.state, ...state }, '', url)
  else window.history.pushState(state, '', url)
}

export function useCheckRouting(enabled, showCheckWorkspace, showNotFound) {
  useEffect(() => {
    if (!enabled) return

    const store = useHistoryStore
    let restoring = false
    const restoreLocation = () => {
      const pathname = window.location.pathname
      const id = checkIdFromPath(pathname)
      const batchId = routeBatch()
      // Selection changes synchronously. Do not push another entry while
      // restoring it; the store handles any later/out-of-order responses.
      restoring = true
      try {
        if (id === null && pathname !== '/') showNotFound?.()
        else showCheckWorkspace()
        const { selectBatch, selectCheck } = store.getState()
        if (pathname === '/' && batchId) void selectBatch(batchId)
        else void selectCheck(id ?? -1, { verifyAccess: true, batchId })
      } finally {
        restoring = false
      }
    }

    const unsubscribe = store.subscribe((state, previous) => {
      const id = state.selectedCheckId
      const batchId = selectionBatch(state)
      if (restoring || (id === previous.selectedCheckId && batchId === selectionBatch(previous))) return
      if (Number.isSafeInteger(id) && id > 0) {
        writeRoute('/check/' + id, batchId, { replace: id === previous.selectedCheckId })
        if (id !== previous.selectedCheckId) showCheckWorkspace()
      } else if (batchId || routeBatch() || isCheckPath(window.location.pathname)) {
        // Batches remain at '/', but get their own browser-history entry.
        writeRoute('/', batchId)
      }
    })

    let active = true
    const { selectedCheckId, selectedBatchId } = store.getState()
    if (checkIdFromPath(window.location.pathname) !== null || routeBatch()) {
      // StrictMode replays mount effects. Only the surviving subscription
      // should start the initial detail request.
      queueMicrotask(() => { if (active) restoreLocation() })
    } else if (window.location.pathname !== '/' || selectedCheckId > 0 || selectedBatchId != null) {
      restoreLocation()
    }
    window.addEventListener('popstate', restoreLocation)
    return () => {
      active = false
      unsubscribe()
      window.removeEventListener('popstate', restoreLocation)
    }
  }, [enabled, showCheckWorkspace, showNotFound])
}
