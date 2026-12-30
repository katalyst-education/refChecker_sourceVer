import { useCallback, useEffect, useRef, useState } from 'react'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useSettingsStore } from '../stores/useSettingsStore'
import { appPageFromPath, batchIdFromPath, checkIdFromPath } from '../utils/checkRoute'

const readEntry = () => ({
  pathname: window.location.pathname,
  batchId: window.history.state?.refcheckerBatchId ?? null,
  below: window.history.state?.refcheckerBelow ?? null,
  settingsSection: window.history.state?.refcheckerSettingsSection ?? null,
})

// Settings, Statistics and Help are layers over a workspace. Store the
// underlying entry in browser history so reload and traversal restore it too.
export function routeChain(entry) {
  const chain = []
  for (let layer = entry; layer; layer = layer.below) chain.push(layer)
  return chain
}

// A check's unconfirmed batch context travels with its own history entry;
// the store exposes it to the UI only after verifying membership.
function selectionRoute(state) {
  const { selectedCheckId: id, selectedBatchId, detailBatchCandidate } = state
  if (Number.isSafeInteger(id) && id > 0) {
    const batchId = selectedBatchId ?? (detailBatchCandidate?.checkId === id ? detailBatchCandidate.batchId : null)
    return { pathname: '/check/' + id, batchId }
  }
  return { pathname: selectedBatchId ? '/batch/' + selectedBatchId : '/', batchId: null }
}

export function useCheckRouting(enabled) {
  const [entry, setEntry] = useState(readEntry)
  const currentEntry = useRef(entry)
  const closingOverlay = useRef(false)
  const publish = useCallback((next) => {
    const current = currentEntry.current
    if (current.pathname === next.pathname && current.batchId === next.batchId &&
        current.settingsSection === next.settingsSection && current.below === next.below) return
    currentEntry.current = next
    setEntry(next)
  }, [])

  const writeRoute = useCallback((pathname, { batchId = null, below = null, settingsSection = null, replace = false } = {}) => {
    const current = readEntry()
    if (current.pathname === pathname && current.batchId === batchId && current.settingsSection === settingsSection) return
    const url = pathname + window.location.search + window.location.hash
    const state = { refcheckerBatchId: batchId, refcheckerBelow: below, refcheckerSettingsSection: settingsSection }
    if (replace) window.history.replaceState({ ...window.history.state, ...state }, '', url)
    else window.history.pushState(state, '', url)
    publish({ pathname, batchId, below, settingsSection })
  }, [publish])

  const navigate = useCallback((pathname, options) => {
    writeRoute(pathname, options)
    if (useSettingsStore.getState().isSettingsOpen) useSettingsStore.getState().closeSettings()
  }, [writeRoute])

  // Go back to a page that is already open further down instead of stacking a copy.
  const revealLayer = useCallback((page) => {
    const index = routeChain(readEntry()).findIndex(layer => appPageFromPath(layer.pathname) === page)
    if (index <= 0) return false
    if (!closingOverlay.current) {
      closingOverlay.current = true
      window.history.go(-index)
    }
    return true
  }, [])

  const openOverlay = (pathname) => {
    if (revealLayer(appPageFromPath(pathname))) return
    const current = readEntry()
    // Help is a detour: a page opened from it takes its place, so closing
    // that page leads to the view below and not back to Help.
    const replace = appPageFromPath(current.pathname) === 'help'
    writeRoute(pathname, { below: replace ? current.below : current, replace })
  }
  const closeOverlay = useCallback((pathname, { includeAbove = false } = {}) => {
    if (closingOverlay.current) return
    const chain = routeChain(readEntry())
    const page = appPageFromPath(pathname)
    let index = chain.findIndex(layer => appPageFromPath(layer.pathname) === page)
    if (index < 0 || (index > 0 && !includeAbove)) return
    // A Help shortcut may open a new Settings section above the old one.
    // Browser Back visits both sections; the explicit Close dismisses both.
    while (chain[index + 1] && appPageFromPath(chain[index + 1].pathname) === page) index++
    if (chain[index].below) {
      // Ignore repeat close requests while traversal is in flight.
      closingOverlay.current = true
      window.history.go(-(index + 1))
    } else {
      navigate('/', { replace: true })
    }
  }, [navigate])

  useEffect(() => {
    if (!enabled) return
    const historyStore = useHistoryStore
    const settingsStore = useSettingsStore
    let restoring = false
    const restoreLocation = (initial = false) => {
      let next = readEntry()
      const previousBase = routeChain(currentEntry.current).at(-1)
      // Support an existing pre-routing batch entry in a browser's history.
      if (next.pathname === '/' && next.batchId) {
        writeRoute('/batch/' + next.batchId, { replace: true })
        next = readEntry()
      } else {
        publish(next)
      }
      const chain = routeChain(next)
      const base = chain.at(-1)
      const settings = chain.find(({ pathname }) => appPageFromPath(pathname) === 'settings')
      const { selectBatch, selectCheck, selectedCheckId, selectedBatchId } = historyStore.getState()
      const { isSettingsOpen, initialSection, openSettings, closeSettings } = settingsStore.getState()
      restoring = true
      try {
        if (settings && (!isSettingsOpen || initialSection !== settings.settingsSection)) openSettings(settings.settingsSection)
        else if (!settings && isSettingsOpen) closeSettings()

        // A selection changed in the background below a page must still follow the restored URL.
        if (!initial && base.pathname === previousBase.pathname && base.batchId === previousBase.batchId &&
            selectionRoute(historyStore.getState()).pathname === base.pathname) return
        const id = checkIdFromPath(base.pathname)
        const batchId = batchIdFromPath(base.pathname)
        if (id !== null) void selectCheck(id, { verifyAccess: true, batchId: base.batchId })
        else if (batchId !== null) void selectBatch(batchId)
        else if (base.pathname === '/' && (selectedCheckId > 0 || selectedBatchId != null)) void selectCheck(-1)
      } finally {
        restoring = false
      }
    }

    const unsubscribeHistory = historyStore.subscribe((state, previous) => {
      if (restoring) return
      const next = selectionRoute(state)
      const before = selectionRoute(previous)
      const current = readEntry()
      if (next.pathname !== before.pathname) {
        // Clearing a selection in the background must not leave a shell page.
        if (next.pathname !== '/' || appPageFromPath(current.pathname) === 'checks') navigate(next.pathname, next)
      } else if (next.batchId !== before.batchId && next.pathname === current.pathname) {
        writeRoute(next.pathname, { batchId: next.batchId, replace: true })
      }
    })

    // Onboarding and account controls can open Settings directly via the store.
    const unsubscribeSettings = settingsStore.subscribe((state, previous) => {
      if (restoring) return
      if (!state.isSettingsOpen && previous.isSettingsOpen) closeOverlay('/settings', { includeAbove: true })
      if (!state.isSettingsOpen) return
      const current = readEntry()
      const page = appPageFromPath(current.pathname)
      if (previous.isSettingsOpen && previous.initialSection === state.initialSection) {
        // The same section was requested again while another page covers Settings.
        if (state.openRequests !== previous.openRequests && page !== 'settings') revealLayer('settings')
        return
      }
      const replace = page === 'settings' || page === 'help'
      writeRoute('/settings', { below: replace ? current.below : current, settingsSection: state.initialSection, replace })
    })

    const onPopState = () => {
      closingOverlay.current = false
      restoreLocation()
    }
    window.addEventListener('popstate', onPopState)
    // StrictMode replays mount effects. Do not start the initial fetch from a
    // subscription that was torn down, or from one that has since navigated.
    let active = true
    const initialEntry = currentEntry.current
    queueMicrotask(() => { if (active && currentEntry.current === initialEntry) restoreLocation(true) })
    return () => {
      active = false
      closingOverlay.current = false
      unsubscribeHistory()
      unsubscribeSettings()
      window.removeEventListener('popstate', onPopState)
    }
  }, [enabled, closeOverlay, navigate, publish, revealLayer, writeRoute])

  const showSelectedWorkspace = () => {
    const { pathname, batchId } = selectionRoute(useHistoryStore.getState())
    navigate(pathname, { batchId })
  }

  return { entry, navigate, openOverlay, closeOverlay, showSelectedWorkspace }
}
