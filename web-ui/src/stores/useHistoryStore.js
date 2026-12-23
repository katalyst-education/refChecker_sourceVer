import { create } from 'zustand'
import { logger } from '../utils/logger'
import * as api from '../utils/api'
import { useCheckStore } from './useCheckStore'
import { referenceMatchesIdentity } from '../utils/referenceIdentity'
import { mergeScanReferences, withFirstReferenceCheck } from '../utils/scanReferences'
import { getCorrectionCandidate } from '../utils/formatters'
import { previewCorrection, revertCorrectionPreview } from '../utils/correctionFields'
import { computeReferenceStats } from '../utils/referenceStatus'

const DETAIL_CACHE_TTL_MS = 30 * 1000
let checkSelectionVersion = 0
let batchSelectionVersion = 0
// Batch data requests in the order they were sent, and the newest one shown.
// A load and a refresh of the same batch can overlap in either direction.
let batchRequestVersion = 0
let batchShownVersion = 0
const terminalRefreshVersions = new Map()
// Counts server-confirmed reference changes per check. A detail response that
// was requested before such a change may still describe the earlier state.
const referenceMutationVersions = new Map()
const referenceMutationVersion = checkId => referenceMutationVersions.get(String(checkId)) || 0
const ACTIVE_CHECK_STATUSES = ['in_progress', 'checking']
const TERMINAL_CHECK_STATUSES = ['completed', 'cancelled', 'error']
const needsUncheckedDetails = check => check?.status === 'cancelled' && !Array.isArray(check.unchecked_references)

const referenceCountFields = {
  errors_count: 'errorsCount', warnings_count: 'warningsCount', suggestions_count: 'suggestionsCount',
  unverified_count: 'withUnverified', refs_with_errors: 'withErrors', refs_with_warnings_only: 'withWarnings',
  refs_with_suggestions_only: 'withSuggestions', refs_verified: 'verified', verified_count: 'verified',
}
const referenceStateFields = ['results', 'unchecked_references', 'reference_lists', 'total_refs', 'processed_refs', ...Object.keys(referenceCountFields)]
const withReferenceCounts = (item, results) => {
  const next = computeReferenceStats(results)
  const partial = item.total_refs > results.length
  const previous = partial ? computeReferenceStats(item.results) : null
  const counts = Object.fromEntries(Object.entries(referenceCountFields).map(([field, count]) => [field,
    partial && Number.isFinite(item[field])
      ? Math.max(0, item[field] + (next?.[count] ?? 0) - (previous?.[count] ?? 0))
      : next?.[count] ?? 0,
  ]))
  return { ...item, ...counts, results }
}
// A history list requested before a confirmed reference change may still hold
// the earlier rows. Its metadata is current; the newer rows and their counters
// stay together, even if the list entry carries no results.
const keepNewerReferenceState = (fetched, requestedVersions, { history, selectedCheck }) => {
  if ((requestedVersions.get(String(fetched.id)) || 0) === referenceMutationVersion(fetched.id)) return fetched
  const existing = history.find(item => item.id === fetched.id)
  const current = Array.isArray(existing?.results) ? existing : selectedCheck?.id === fetched.id ? selectedCheck : existing
  if (!current) return fetched
  const fields = referenceStateFields.filter(field => Object.hasOwn(current, field))
  return { ...fetched, ...Object.fromEntries(fields.map(field => [field, current[field]])) }
}

/**
 * Processed count for a history row reconciled with its detail. Prefers the
 * backend value; older API responses omit it, and then a completed check has
 * processed all of its references (as buildReferenceSummary assumes), while a
 * running one counts the results that already have a status.
 */
export function reconciledProcessedRefs(detail, results = []) {
  if (detail?.processed_refs != null) return detail.processed_refs
  if (detail?.status === 'completed' && !results.length) return detail.total_refs || 0
  return results.filter(r => r && r.status && r.status !== 'pending' && r.status !== 'checking').length
}

/**
 * Store for check history management
 */
export const useHistoryStore = create((set, get) => ({
  // State
  history: [],
  selectedCheckId: null,
  selectedCheck: null,
  // Batch summary selection (v0.7.45). When the user clicks a Batch
  // row header in the sidebar, this gets set and the MainPanel
  // renders BatchSummaryView instead of the normal check view.
  // Clicking a child paper in the batch sets selectedCheckId AND
  // remembers selectedBatchId so the per-paper view can render a
  // "← Back to batch" link.
  selectedBatchId: null,
  selectedBatch: null, // { batch_id, batch_label?, total, checks: [...] }
  detailBatchCandidate: null, // { checkId, batchId }; routing only, until detail confirms membership
  isLoadingBatch: false,
  batchError: null, // set when selectBatch fails/times out so the view can offer Retry
  isLoading: false,
  isLoadingDetail: false,
  detailError: false,
  detailErrorStatus: null,
  detailCache: {}, // checkId -> { check, fetchedAt }
  error: null,
  placeholderAdded: false, // tracks whether we've already injected the placeholder automatically

  // Actions
  fetchHistory: async (limit = 50) => {
    logger.info('HistoryStore', 'fetchHistory called')
    set({ isLoading: true, error: null })
    try {
      const requestedVersions = new Map(referenceMutationVersions)
      const response = await api.getHistory(limit)
      const fetched = response.data
      let historyWorking = Array.isArray(fetched) ? [...fetched] : []
      const checkState = useCheckStore.getState()
      const hasActiveCheck = checkState.status === 'checking' && !!checkState.currentCheckId
      const activeInList = hasActiveCheck && historyWorking.some(item => item.id === checkState.currentCheckId)

      // If backend now shows the current check as finished, hydrate CheckStore with the latest detail
      const currentItem = historyWorking.find(item => item.id === checkState.currentCheckId)
      if (currentItem && hasActiveCheck && currentItem.status !== 'in_progress') {
        logger.info('HistoryStore', 'Detected completed/non-in-progress state for current check, hydrating detail', { id: currentItem.id, status: currentItem.status })
        try {
          const mutationVersion = referenceMutationVersion(currentItem.id)
          const detail = (await api.getCheckDetail(currentItem.id)).data
          const live = useCheckStore.getState()
          const stillCurrent = live.status === 'checking' && live.currentCheckId === currentItem.id
            && live.sessionId === checkState.sessionId && detail?.id === currentItem.id
            && (!detail.session_id || detail.session_id === live.sessionId)
            && mutationVersion === referenceMutationVersion(currentItem.id)

          const verifiedCount = Math.max((detail.total_refs || 0) - (detail.errors_count || 0) - (detail.warnings_count || 0) - (detail.suggestions_count || 0) - (detail.unverified_count || 0), 0)

          if (stillCurrent) useCheckStore.setState({
            status: detail.status || 'completed',
            statusMessage: detail.status === 'completed' ? 'Check completed' : `Status: ${detail.status || ''}`,
            currentCheckId: detail.id,
            paperTitle: detail.paper_title,
            paperSource: detail.paper_source,
            providerHealth: detail.provider_health ?? null,
            references: Array.isArray(detail.results)
                ? detail.results.map((ref, index) => ({
                  ...ref,
                  index,
                  status: ref.status || 'checked',
                  errors: ref.errors || [],
                  warnings: ref.warnings || [],
                  authoritative_urls: ref.authoritative_urls || [],
                }))
                : [],
            stats: {
              total_refs: detail.total_refs || 0,
              processed_refs: detail.total_refs || 0,
              verified_count: verifiedCount,
              errors_count: detail.errors_count || 0,
              warnings_count: detail.warnings_count || 0,
              suggestions_count: detail.suggestions_count || 0,
              unverified_count: detail.unverified_count || 0,
              refs_with_issues: detail.refs_with_issues || 0,
              refs_verified: detail.refs_verified || verifiedCount,
              progress_percent: 100,
            },
            completedCheckId: detail.status === 'completed' ? detail.id : null,
          })
        } catch (hydrateErr) {
          logger.error('HistoryStore', 'Failed to hydrate current check detail', hydrateErr)
        }
      }

      // For in_progress items, fetch detail to get current progress and results
      const inProgressItems = historyWorking
          .filter(item => item.status === 'in_progress')
          .slice(0, 5) // cap to avoid excessive calls

      for (const item of inProgressItems) {
        try {
          const detail = (await api.getCheckDetail(item.id)).data

          // Prefer backend progress; processed count is pipeline progress, not a
          // status bucket. The fallback is only for older API responses.
          const results = Array.isArray(detail.results) ? detail.results : []
          const processedRefs = reconciledProcessedRefs(detail, results)

          // Update the item with full progress info
          historyWorking = historyWorking.map(h => h.id === item.id
              ? {
                ...h,
                status: detail.status || 'in_progress',
                total_refs: detail.total_refs || 0,
                processed_refs: processedRefs,
                errors_count: detail.errors_count || 0,
                warnings_count: detail.warnings_count || 0,
                suggestions_count: detail.suggestions_count || 0,
                unverified_count: detail.unverified_count || 0,
                refs_with_errors: detail.refs_with_errors || 0,
                refs_with_warnings_only: detail.refs_with_warnings_only || 0,
                results: results, // Store results for display
                session_id: item.session_id, // Preserve session_id from history API
              }
              : h)

          // Register this session for WebSocket reconnection
          if (item.session_id && detail.status === 'in_progress') {
            useCheckStore.getState().registerSession(item.session_id, item.id)
          }

          logger.info('HistoryStore', 'Loaded progress for in_progress item', {
            id: item.id,
            status: detail.status,
            total_refs: detail.total_refs,
            processed_refs: processedRefs,
            session_id: item.session_id
          })
        } catch (err) {
          logger.warn('HistoryStore', 'Failed to load in_progress item detail', { id: item.id, error: err?.message })
        }
      }


      // If backend didn't return the active check yet, inject a client-side placeholder
      const historyWithActive = (!activeInList && hasActiveCheck)
          ? [{
            id: checkState.currentCheckId,
            paper_title: checkState.paperTitle || checkState.paperSource || 'In-progress check',
            paper_source: checkState.paperSource || '',
            custom_label: null,
            timestamp: new Date().toISOString(),
            total_refs: checkState.stats?.total_refs || 0,
            errors_count: checkState.stats?.errors_count || 0,
            warnings_count: checkState.stats?.warnings_count || 0,
            suggestions_count: checkState.stats?.suggestions_count || 0,
            unverified_count: checkState.stats?.unverified_count || 0,
            llm_provider: null,
            llm_model: null,
            status: 'in_progress',
            source_type: 'url',
            placeholder: false,
          }, ...historyWorking]
          : historyWorking
      if (!activeInList && hasActiveCheck) {
        logger.info('HistoryStore', 'Injected active check into history', { id: checkState.currentCheckId })
      }

      logger.info('HistoryStore', `Fetched ${historyWithActive.length} items (including injected) from API`)

      // Merge fetched history with in-memory state, preserving WebSocket-provided updates
      // that are "more complete" (e.g., completed > in_progress)
      const statusPriority = { 'completed': 3, 'error': 2, 'cancelled': 2, 'in_progress': 1, 'idle': 0 }
      const currentState = get()
      const currentHistory = currentState.history

      // First, merge fetched items with existing in-memory state
      const mergedHistory = historyWithActive.map(listed => {
        const existing = currentHistory.find(h => h.id === listed.id)
        const fetched = keepNewerReferenceState(listed, requestedVersions, currentState)
        if (!existing) return fetched

        // If in-memory status is "more complete" than fetched, preserve in-memory data
        const existingPriority = statusPriority[existing.status] ?? 0
        const fetchedPriority = statusPriority[fetched.status] ?? 0

        if (existingPriority > fetchedPriority) {
          logger.info('HistoryStore', `Preserving in-memory status for ${fetched.id}`, {
            inMemory: existing.status,
            fetched: fetched.status
          })
          return { ...fetched, ...existing }
        }
        // For in_progress items, always prefer in-memory data over API data.
        // WebSocket delivers real-time stats (refs_with_errors, etc.) that
        // the DB may not have persisted yet (saves happen every 3 refs).
        // Without this, API polling overwrites live WS values with stale data.
        if (existing.status === 'in_progress' && fetched.status === 'in_progress') {
          return { ...fetched, ...existing }
        }
        return fetched
      })

      // Also preserve any locally-added items (e.g., just-started checks) that aren't in the fetch results yet
      // Only preserve items that are in_progress (active checks) - completed/error items not in API were deleted
      const fetchedIds = new Set(historyWithActive.map(h => h.id))
      const localOnlyItems = currentHistory.filter(h =>
          h.id !== -1 &&
          !fetchedIds.has(h.id) &&
          h.status === 'in_progress'  // Only preserve in-progress items (newly started checks)
      )
      if (localOnlyItems.length > 0) {
        logger.info('HistoryStore', `Preserving ${localOnlyItems.length} locally-added items not yet in API`)
        // Add them at the beginning (most recent first)
        mergedHistory.unshift(...localOnlyItems)
      }

      set({ history: mergedHistory, isLoading: false })
      logger.info('HistoryStore', `Set ${mergedHistory.length} history items (merged)`)

      // Keep selected check detail in sync with updated history status
      const { selectedCheckId, selectedCheck, isLoadingDetail, detailError } = get()
      const selectedFromList = historyWithActive.find(h => h.id === selectedCheckId)
      const statusChanged = selectedFromList && selectedCheck && selectedFromList.status !== selectedCheck.status
      const needsDetailRefresh = !isLoadingDetail && !detailError && selectedCheckId > 0 && (statusChanged || !selectedCheck)

      if (needsDetailRefresh) {
        const selectionVersion = checkSelectionVersion
        logger.info('HistoryStore', `Refreshing selected check ${selectedCheckId} after history fetch`)
        try {
          let check, mutationVersion
          do {
            mutationVersion = referenceMutationVersion(selectedCheckId)
            check = (await api.getCheckDetail(selectedCheckId)).data
            if (get().selectedCheckId !== selectedCheckId || selectionVersion !== checkSelectionVersion) return
          } while (mutationVersion !== referenceMutationVersion(selectedCheckId))

          // Only adopt session if this is a reconnection (not the session we just started)
          // Don't adopt if we're already checking (means we just started a new check)
          const checkStoreState = useCheckStore.getState()
          const isAlreadyChecking = checkStoreState.status === 'checking'
          const isSameSession = checkStoreState.sessionId === check.session_id
          if (check.status === 'in_progress' && check.session_id && !isAlreadyChecking && !isSameSession) {
            useCheckStore.getState().adoptSession(check)
          }

          set({ selectedCheck: check })
        } catch (err) {
          logger.error('HistoryStore', `Failed to refresh selected check ${selectedCheckId}`, err)
        }
      }
    } catch (error) {
      logger.error('HistoryStore', 'Failed to fetch history', error)
      set({ error: error.message, isLoading: false })
    }
  },

  // Called once on app startup to ensure placeholder exists
  initializeWithPlaceholder: async (limit = 50) => {
    const state = get()
    if (state.placeholderAdded) {
      logger.info('HistoryStore', 'Placeholder already added, skipping initialization')
      return
    }

    // Mark as added immediately to prevent duplicate calls
    set({ placeholderAdded: true, isLoading: true, error: null })

    logger.info('HistoryStore', 'Starting initializeWithPlaceholder API call')

    // Retry logic with exponential backoff for server startup race condition
    const maxRetries = 5
    const baseDelay = 1000 // 1 second
    let lastError = null

    for (let attempt = 1; attempt <= maxRetries; attempt++) {
      try {
        logger.info('HistoryStore', `Attempting to fetch history (attempt ${attempt}/${maxRetries})`)

        // Create a timeout promise for this attempt
        const timeoutPromise = new Promise((_, reject) =>
            setTimeout(() => reject(new Error('Connection timeout')), 10000)
        )

        const requestedVersions = new Map(referenceMutationVersions)
        const response = await Promise.race([
          api.getHistory(limit),
          timeoutPromise
        ])

        // Success! Process the response
        const fetched = response.data
        let historyWorking = Array.isArray(fetched) ? [...fetched] : []

        // For in_progress items, fetch detail to get current progress and results
        const inProgressItems = historyWorking
            .filter(item => item.status === 'in_progress')
            .slice(0, 5)

        for (const item of inProgressItems) {
          try {
            const detail = (await api.getCheckDetail(item.id)).data

            // Prefer backend progress; processed count is pipeline progress, not
            // a status bucket. The fallback is only for older API responses.
            const results = Array.isArray(detail.results) ? detail.results : []
            const processedRefs = reconciledProcessedRefs(detail, results)

            // Update the item with full progress info
            historyWorking = historyWorking.map(h => h.id === item.id
                ? {
                  ...h,
                  status: detail.status || 'in_progress',
                  total_refs: detail.total_refs || 0,
                  processed_refs: processedRefs,
                  errors_count: detail.errors_count || 0,
                  warnings_count: detail.warnings_count || 0,
                  suggestions_count: detail.suggestions_count || 0,
                  unverified_count: detail.unverified_count || 0,
                  refs_with_errors: detail.refs_with_errors || 0,
                  refs_with_warnings_only: detail.refs_with_warnings_only || 0,
                  results: results,
                  session_id: item.session_id,
                }
                : h)

            // Register this session for WebSocket reconnection
            if (item.session_id && detail.status === 'in_progress') {
              useCheckStore.getState().registerSession(item.session_id, item.id)
            }

            logger.info('HistoryStore', 'Startup: loaded progress for in_progress item', {
              id: item.id,
              status: detail.status,
              total_refs: detail.total_refs,
              processed_refs: processedRefs,
              session_id: item.session_id
            })
          } catch (err) {
            logger.warn('HistoryStore', 'Startup: failed to load in_progress item detail', { id: item.id, error: err?.message })
          }
        }

        logger.info('HistoryStore', `Fetched ${historyWorking.length} items, adding placeholder`)

        const placeholder = {
          id: -1,
          paper_title: 'New SourceVerify',
          paper_source: '',
          custom_label: null,
          timestamp: null,
          total_refs: 0,
          errors_count: 0,
          warnings_count: 0,
          suggestions_count: 0,
          unverified_count: 0,
          llm_provider: null,
          llm_model: null,
          status: 'idle',
          source_type: 'url',
          placeholder: true,
        }

        set(state => ({
          // A check opened by its link may already carry a confirmed change.
          history: [placeholder, ...historyWorking.map(item => keepNewerReferenceState(item, requestedVersions, state))],
          isLoading: false,
          error: null,
          // Bootstrap populates the list, but a check may already be open.
          ...(state.selectedCheckId == null && state.selectedBatchId == null ? { selectedCheckId: -1 } : {}),
        }))
        logger.info('HistoryStore', `Initialized with placeholder and ${historyWorking.length} history items`)
        return // Success - exit the function

      } catch (error) {
        lastError = error
        logger.warn('HistoryStore', `Attempt ${attempt}/${maxRetries} failed: ${error.message}`)

        if (attempt < maxRetries) {
          // Exponential backoff: 1s, 2s, 4s, 8s, 16s
          const delay = baseDelay * Math.pow(2, attempt - 1)
          logger.info('HistoryStore', `Retrying in ${delay}ms...`)
          await new Promise(resolve => setTimeout(resolve, delay))
        }
      }
    }

    // All retries exhausted - initialize with placeholder only
    logger.error('HistoryStore', `Failed to fetch history after ${maxRetries} attempts`, lastError)

    const placeholder = {
      id: -1,
      paper_title: 'New SourceVerify',
      paper_source: '',
      custom_label: null,
      timestamp: null,
      total_refs: 0,
      errors_count: 0,
      warnings_count: 0,
      suggestions_count: 0,
      unverified_count: 0,
      llm_provider: null,
      llm_model: null,
      status: 'idle',
      source_type: 'url',
      placeholder: true,
    }

    set(state => ({
      history: [placeholder],
      error: `Failed to connect to server after ${maxRetries} attempts. History will load when server is available.`,
      isLoading: false,
      ...(state.selectedCheckId == null && state.selectedBatchId == null ? { selectedCheckId: -1 } : {}),
    }))

    // Schedule a background retry to fetch history once server is up
    setTimeout(() => {
      logger.info('HistoryStore', 'Background retry: attempting to fetch history')
      get().fetchHistory()
    }, 5000)
  },

  selectCheck: async (id, opts) => {
    const selectionVersion = ++checkSelectionVersion
    ++batchSelectionVersion
    set({ isLoadingBatch: false, detailError: false, detailErrorStatus: null })
    const verifyAccess = opts?.verifyAccess
    const force = opts?.force || verifyAccess
    // Special placeholder for starting a new check without hitting the API
    if (id === -1) {
      set({ selectedCheckId: -1, selectedCheck: null, selectedBatchId: null, selectedBatch: null, detailBatchCandidate: null,
        isLoadingDetail: false, batchError: null, error: null })
      return
    }

    const stateSnapshot = get()
    const existingHistoryItem = stateSnapshot.history.find(h => h.id === id)
    const cachedDetail = stateSnapshot.detailCache[id]
    const cacheIsFresh = !!(cachedDetail && (Date.now() - cachedDetail.fetchedAt) < DETAIL_CACHE_TTL_MS)

    // Publish the check and its batch context together so routing never
    // replaces the outgoing child's history entry with a cleared batch.
    // Explicit batch opens keep their context even before history loads.
    const sameCheck = stateSnapshot.selectedCheckId === id
    const localCheck = existingHistoryItem ?? cachedDetail?.check ?? (sameCheck ? stateSnapshot.selectedCheck : null)
    const currentBatchId = stateSnapshot.selectedBatchId
    const clearBatch = verifyAccess || (currentBatchId != null && !opts?.preserveBatch &&
      (localCheck ? localCheck.batch_id !== currentBatchId : !sameCheck))
    const batchPatch = { detailBatchCandidate: null, ...(clearBatch ? { selectedBatchId: null, selectedBatch: null } : {}) }
    // Checks outside recent history may still belong to the current batch.
    const pendingBatch = stateSnapshot.detailBatchCandidate?.checkId === id ? stateSnapshot.detailBatchCandidate.batchId : null
    const batchToVerify = verifyAccess ? opts.batchId : pendingBatch ?? (clearBatch && !localCheck ? currentBatchId : null)
    const allowLocalDetail = !verifyAccess && !batchToVerify

    // If user re-selects the currently shown check, avoid unnecessary work —
    // unless caller forces a refetch (e.g. after Apply Fix / Re-verify, where
    // the live results must update the badge + summary tiles).
    if (allowLocalDetail && !force && sameCheck && stateSnapshot.selectedCheck && !stateSnapshot.isLoadingDetail &&
        !needsUncheckedDetails(stateSnapshot.selectedCheck)) {
      if (clearBatch) set(batchPatch)
      return
    }

    // Fast-path for recently loaded completed/cancelled/error checks.
    if (allowLocalDetail && !force && cacheIsFresh && cachedDetail?.check?.status !== 'in_progress') {
      set({ ...batchPatch, selectedCheckId: id, selectedCheck: cachedDetail.check, isLoadingDetail: false, error: null })
      return
    }

    // If we have an in-progress check with results in memory, use that directly without API call
    if (allowLocalDetail && existingHistoryItem?.status === 'in_progress' && existingHistoryItem?.results?.length > 0) {
      set({
        ...batchPatch,
        selectedCheckId: id,
        selectedCheck: existingHistoryItem,
        isLoadingDetail: false,
        error: null
      })
      return
    }

    // Show whatever local data we have immediately to reduce perceived selection latency.
    if (allowLocalDetail && existingHistoryItem) {
      const hasLocalResults = Array.isArray(existingHistoryItem.results) && existingHistoryItem.results.length > 0
      set({
        ...batchPatch,
        selectedCheckId: id,
        selectedCheck: existingHistoryItem,
        isLoadingDetail: !hasLocalResults,
        error: null,
      })

      // Completed checks with local results are normally already fully
      // viewable — skip the API roundtrip. But `force` callers (Remove,
      // Restore, Apply Fix, Re-verify) need the *server's* fresh results
      // to land so the HealthBadge and Summary counters track the
      // mutation; without this short-circuit bypass, the optimistic UI
      // update gets reverted by stale local data on the next reload.
      if (!force && hasLocalResults && existingHistoryItem.status !== 'in_progress' && !needsUncheckedDetails(existingHistoryItem)) {
        return
      }
    }

    // URL access and unconfirmed batch membership must be checked on the server.
    set(state => ({
      selectedCheckId: id,
      selectedCheck: allowLocalDetail && state.selectedCheck?.id === id ? state.selectedCheck : null,
      ...batchPatch,
      detailBatchCandidate: batchToVerify ? { checkId: id, batchId: batchToVerify } : null,
      isLoadingDetail: true,
      error: null,
    }))
    try {
      logger.info('HistoryStore', `Loading check details for ${id}`)
      let check
      let mutationVersion
      do {
        mutationVersion = referenceMutationVersion(id)
        check = (await api.getCheckDetail(id)).data
        // A slower response must respect a newer selection, including a return
        // to the same check while its earlier request is still pending.
        if (get().selectedCheckId !== id || selectionVersion !== checkSelectionVersion) return
        // A verdict confirmed meanwhile is newer than this response: load again.
      } while (mutationVersion !== referenceMutationVersion(id))

      // Only adopt session if this is a reconnection (not the session we just started)
      // Don't adopt if we're already checking (means we just started a new check)
      const checkStoreState = useCheckStore.getState()
      const isAlreadyChecking = checkStoreState.status === 'checking'
      const isSameSession = checkStoreState.sessionId === check.session_id
      if (check.status === 'in_progress' && check.session_id && !isAlreadyChecking && !isSameSession) {
        useCheckStore.getState().adoptSession(check)
      }

      // Sync history list item, but DON'T overwrite WebSocket updates with stale backend data
      // Use priority-based merge: completed > in_progress, and higher counts win
      const statusPriority = { 'completed': 3, 'error': 2, 'cancelled': 2, 'in_progress': 1, 'idle': 0 }

      set(state => {
        const existingItem = state.history.find(h => h.id === id)
        const existingPriority = statusPriority[existingItem?.status] ?? 0
        const fetchedPriority = statusPriority[check.status] ?? 0

        // If in-memory has higher priority status, or same status with more progress data, keep in-memory
        const existingProcessed = existingItem?.processed_refs || 0
        const fetchedProcessed = check.processed_refs || 0
        const keepExisting = existingItem && (
            existingPriority > fetchedPriority ||
            (existingPriority === fetchedPriority && existingItem.status === 'in_progress' && existingProcessed > fetchedProcessed)
        )

        // For selectedCheck, merge in-memory data into fetched results
        // Only prefer in-memory results for in-progress checks where WS updates are fresher.
        // For completed/error/cancelled, the API has the authoritative final results.
        const existingResults = existingItem?.results || []
        const fetchedResults = check.results || []
        const uncheckedDetails = check.status === 'cancelled' ? { unchecked_references: check.unchecked_references ?? [] } : {}
        const isInProgress = existingItem?.status === 'in_progress' || check.status === 'in_progress'
        const useExistingResults = isInProgress && existingResults.length > 0 &&
            (fetchedResults.length === 0 || existingResults.length >= fetchedResults.length)

        const mergedSelectedCheck = keepExisting && existingItem.status === 'in_progress'
            ? {
              ...check,
              status: existingItem.status,
              total_refs: existingItem.total_refs || check.total_refs,
              processed_refs: existingItem.processed_refs || check.processed_refs,
              errors_count: existingItem.errors_count ?? check.errors_count,
              warnings_count: existingItem.warnings_count ?? check.warnings_count,
              suggestions_count: existingItem.suggestions_count ?? check.suggestions_count,
              unverified_count: existingItem.unverified_count ?? check.unverified_count,
              results: useExistingResults ? existingResults : fetchedResults,
            }
            : {
              ...check,
              ...uncheckedDetails,
              // Even if not keeping existing status, preserve results if in-memory has more
              results: useExistingResults ? existingResults : fetchedResults,
            }

        return {
          selectedCheck: mergedSelectedCheck,
          isLoadingDetail: false,
          selectedCheckId: id,
          detailBatchCandidate: null,
          // A direct URL has no trusted batch hint. Use the accessible detail
          // response, not browser history, to restore its parent.
          ...(verifyAccess ? { selectedBatchId: check.batch_id ?? null }
            : batchToVerify && check.batch_id === batchToVerify ? { selectedBatchId: batchToVerify } : {}),
          detailCache: {
            ...state.detailCache,
            [id]: { check: mergedSelectedCheck, fetchedAt: Date.now() },
          },
          history: state.history.map(h =>
              h.id === id
                  ? keepExisting
                      ? {
                        ...h,
                        // Keep fresher in-memory status/progress, but ensure results are present
                        // so sidebar counts can be derived with the same logic as Summary.
                        results: h.results?.length ? h.results : (useExistingResults ? existingResults : fetchedResults),
                        paper_title: check.paper_title || h.paper_title,
                        reference_lists: check.reference_lists ?? h.reference_lists,
                      }
                      : {
                        ...h,
                        ...uncheckedDetails,
                        status: check.status,
                        total_refs: check.total_refs,
                        processed_refs: check.processed_refs,
                        errors_count: check.errors_count,
                        warnings_count: check.warnings_count,
                        suggestions_count: check.suggestions_count,
                        unverified_count: check.unverified_count,
                        refs_with_errors: check.refs_with_errors,
                        refs_with_warnings_only: check.refs_with_warnings_only,
                        results: useExistingResults ? existingResults : fetchedResults,
                        paper_title: check.paper_title || h.paper_title,
                        reference_lists: check.reference_lists ?? h.reference_lists,
                      }
                  : h
          ),
        }
      })
      logger.info('HistoryStore', 'Check details loaded and history synced', {
        title: check.paper_title,
        refs: check.total_refs,
        status: check.status,
      })
    } catch (error) {
      if (get().selectedCheckId !== id || selectionVersion !== checkSelectionVersion) return
      logger.error('HistoryStore', 'Failed to load check details', error)
      const status = error.response?.status
      const inaccessible = [401, 403, 404].includes(status)
      const temporaryFailure = status == null || status === 408 || status === 429 || status >= 500
      set(state => {
        const detailCache = { ...state.detailCache }
        if (inaccessible) delete detailCache[id]
        return {
          error: error.message,
          detailError: inaccessible || !state.selectedCheck,
          detailErrorStatus: status ?? null,
          isLoadingDetail: false,
          ...(!temporaryFailure ? { detailBatchCandidate: null } : {}),
          selectedCheck: inaccessible ? null : state.selectedCheck,
          ...(inaccessible ? { detailCache, history: state.history.filter(item => item.id !== id) } : {}),
        }
      })
    }
  },

  clearSelection: () => {
    ++checkSelectionVersion
    ++batchSelectionVersion
    set({ selectedCheckId: null, selectedCheck: null, selectedBatchId: null, selectedBatch: null, detailBatchCandidate: null, isLoadingDetail: false, detailError: false, detailErrorStatus: null, isLoadingBatch: false })
  },

  // Select a batch — opens the BatchSummaryView in MainPanel. Also
  // fetches the batch detail so the view can render immediately.
  selectBatch: async (batchId) => {
    const selectionVersion = ++batchSelectionVersion
    if (!batchId) {
      set({ selectedBatchId: null, selectedBatch: null, detailBatchCandidate: null, batchError: null, isLoadingBatch: false })
      return
    }
    ++checkSelectionVersion
    set(state => ({ selectedBatchId: batchId, selectedBatch: state.selectedBatch?.batch_id === batchId ? state.selectedBatch : null, detailBatchCandidate: null,
      selectedCheckId: null, selectedCheck: null, isLoadingDetail: false, detailError: false, detailErrorStatus: null, isLoadingBatch: true, batchError: null }))
    const requestVersion = ++batchRequestVersion
    let timeoutId
    try {
      // Hard ceiling so a slow/hung backend can never strand the panel on
      // "Loading batch…" forever — the view surfaces a retryable error
      // instead. 45s is comfortably above a healthy response yet well
      // under the axios default, so the user gets feedback either way.
      const timeoutPromise = new Promise((_, reject) => {
        timeoutId = setTimeout(() => reject(new Error('Batch load timed out — the server may be busy.')), 45000)
      })
      const resp = await Promise.race([api.getBatch(batchId), timeoutPromise])
      // v0.7.55 (per full-stack review round 2): only commit the
      // result if `selectedBatchId` is still THIS batch. Without
      // this guard a rapid sidebar click between selectBatch and
      // its await landed the resolved batch into `selectedBatch`
      // even after `selectCheck` had nulled `selectedBatchId`,
      // leaving an orphan data object that the UI never showed.
      if (get().selectedBatchId === batchId && selectionVersion === batchSelectionVersion) {
        // A refresh sent after this load may already show newer data.
        const newest = requestVersion > batchShownVersion
        if (newest) batchShownVersion = requestVersion
        set({ ...(newest ? { selectedBatch: resp.data } : {}), isLoadingBatch: false, batchError: null })
      }
    } catch (e) {
      logger.error('HistoryStore', 'selectBatch failed', e)
      // v0.7.56 (per full-stack review round 3): same race-token
      // guard on the error path. A failed fetch that resolves AFTER
      // the user navigated away should NOT surface its error toast
      // onto the unrelated view they're now on. We write a dedicated
      // `batchError` (not the shared `error`) so BatchSummaryView can
      // render a Retry affordance instead of an indefinite spinner.
      if (get().selectedBatchId === batchId && selectionVersion === batchSelectionVersion) {
        const msg = e?.response?.data?.detail || e?.message || 'Failed to load batch'
        set({ isLoadingBatch: false, batchError: msg })
      }
    } finally {
      clearTimeout(timeoutId)
    }
  },

  // Reload the data of the shown batch without selecting anything. The late
  // answer to a batch action must not bring the reader back to the overview.
  refreshBatch: async (batchId) => {
    if (!batchId || get().selectedBatchId !== batchId) return
    const selectionVersion = batchSelectionVersion
    const requestVersion = ++batchRequestVersion
    try {
      const resp = await api.getBatch(batchId)
      // Answers may arrive out of order: never go back behind a newer request.
      if (get().selectedBatchId === batchId && selectionVersion === batchSelectionVersion && requestVersion > batchShownVersion) {
        batchShownVersion = requestVersion
        set({ selectedBatch: resp.data })
      }
    } catch (e) {
      logger.warn('HistoryStore', 'Could not refresh batch', { batchId, error: e?.message })
    }
  },

  // Open a child of the currently-selected batch. Keeps selectedBatchId
  // set so the per-paper view can render "← Back to batch".
  openBatchChild: async (checkId) => {
    const currentBatchId = get().selectedBatchId
    return get().selectCheck(checkId, { force: true, preserveBatch: !!currentBatchId })
  },

  // Return to the batch summary from a child paper.
  backToBatch: () => {
    const batchId = get().selectedBatchId
    if (!batchId) return
    set({ selectedCheckId: null, selectedCheck: null })
    // Re-fetch the batch so progress counters reflect any updates
    // since the user drilled in.
    get().selectBatch(batchId)
  },

  // Preview cited values and retain findings until the server response arrives.
  optimisticApplyCorrection: (refId) => {
    const { selectedCheck } = get()
    if (!selectedCheck || !Array.isArray(selectedCheck.results)) return
    const findHit = (r, i) => referenceMatchesIdentity(r, i, refId)
    const nextResults = selectedCheck.results.map((r, i) => {
      if (!findHit(r, i)) return r
      return previewCorrection(r, getCorrectionCandidate(r))
    })
    set({ selectedCheck: { ...selectedCheck, results: nextResults } })
  },

  // Roll one optimistic correction back to its pre-correction snapshot so the
  // HealthBadge / list react instantly on Restore for a history-viewed check.
  optimisticRevertCorrection: (refId) => {
    const { selectedCheck } = get()
    if (!selectedCheck || !Array.isArray(selectedCheck.results)) return
    let touched = false
    const nextResults = selectedCheck.results.map((r, i) => {
      const hit = referenceMatchesIdentity(r, i, refId)
      if (!hit || !r?._pre_correction) return r
      touched = true
      return revertCorrectionPreview(r)
    })
    if (touched) set({ selectedCheck: { ...selectedCheck, results: nextResults } })
  },

  // Revert EVERY optimistic correction (bulk Reset) so the badge returns to the
  // pre-apply state for a history-viewed check.
  revertAllOptimisticCorrections: () => {
    const { selectedCheck } = get()
    if (!selectedCheck || !Array.isArray(selectedCheck.results)) return
    let touched = false
    const nextResults = selectedCheck.results.map((r) => {
      if (!r?._pre_correction) return r
      touched = true
      return revertCorrectionPreview(r)
    })
    if (touched) set({ selectedCheck: { ...selectedCheck, results: nextResults } })
  },

  // Optimistically drop a reference from the historical-view results so the
  // HealthBadge / list move the instant the user clicks Remove (displayRefs
  // reads selectedCheck.results for non-current checks). reloadCheck() reconciles
  // with the server afterwards.
  optimisticRemoveReference: (refId) => {
    const { selectedCheck } = get()
    if (!selectedCheck || !Array.isArray(selectedCheck.results)) return
    const next = selectedCheck.results.filter((r, i) => (
      !referenceMatchesIdentity(r, i, refId)
    ))
    if (next.length !== selectedCheck.results.length) {
      set({ selectedCheck: { ...selectedCheck, results: next } })
    }
  },

  restoreHistoryReference: (checkId, reference, position) => {
    const identity = reference.ref_uid ? `uid:${reference.ref_uid}` : reference.id ? `id:${reference.id}` : null
    const restore = item => {
      if (item?.id !== checkId || !Array.isArray(item.results)) return item
      if (identity && item.results.some((row, index) => referenceMatchesIdentity(row, index, identity))) return item
      const results = item.results.slice()
      results.splice(Math.max(0, Math.min(position, results.length)), 0, reference)
      return { ...item, results }
    }
    set(state => ({
      history: state.history.map(restore), selectedCheck: restore(state.selectedCheck),
      detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => key !== String(checkId))),
    }))
  },

  removeHistoryReference: (checkId, identity) => {
    const remove = item => item?.id === checkId && Array.isArray(item.results)
      ? { ...item, results: item.results.filter((row, index) => !referenceMatchesIdentity(row, index, identity)) }
      : item
    set(state => ({
      history: state.history.map(remove), selectedCheck: remove(state.selectedCheck),
      detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => key !== String(checkId))),
    }))
  },

  updateLabel: async (id, label) => {
    if (id === -1) return // don't persist or label the placeholder
    try {
      logger.info('HistoryStore', `Updating label for ${id}`, { label })
      await api.updateCheckLabel(id, label)

      set(state => ({
        detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => key !== String(id))),
        history: state.history.map(h =>
            h.id === id ? { ...h, custom_label: label } : h
        ),
        selectedCheck: state.selectedCheck?.id === id
            ? { ...state.selectedCheck, custom_label: label }
            : state.selectedCheck
      }))

      logger.info('HistoryStore', 'Label updated')
    } catch (error) {
      logger.error('HistoryStore', 'Failed to update label', error)
      throw error
    }
  },

  refreshTerminalCheck: async (id) => {
    const initial = get()
    const initialItem = initial.history.find(item => item.id === id)
    const initialSelected = initial.selectedCheck?.id === id ? initial.selectedCheck : null
    const terminal = initialItem || initialSelected
    if (!terminal || !TERMINAL_CHECK_STATUSES.includes(terminal.status)) return
    const version = (terminalRefreshVersions.get(id) || 0) + 1
    terminalRefreshVersions.set(id, version)
    try {
      const check = (await api.getCheckDetail(id)).data
      if (check?.id !== id || !TERMINAL_CHECK_STATUSES.includes(check.status)) return
      set(state => {
        const currentItem = state.history.find(item => item.id === id)
        const currentSelected = state.selectedCheck?.id === id ? state.selectedCheck : null
        // A newer edit, detail load, deletion, or restarted run owns its state.
        if (terminalRefreshVersions.get(id) !== version || currentItem !== initialItem
          || (currentSelected && currentSelected !== initialSelected && currentSelected !== initialItem)
          || (currentItem && !TERMINAL_CHECK_STATUSES.includes(currentItem.status))) return state
        const refreshed = { ...(initialItem || initialSelected), ...check }
        return {
          history: state.history.map(item => item.id === id ? refreshed : item),
          selectedCheck: currentSelected ? { ...currentSelected, ...check } : state.selectedCheck,
          detailCache: { ...state.detailCache, [id]: { check: refreshed, fetchedAt: Date.now() } },
        }
      })
    } catch (error) {
      logger.warn('HistoryStore', 'Could not refresh completed check detail', { id, error: error?.message })
    }
  },

  updateHistoryProgress: (id, payload = {}) => {
    if (!id) {
      logger.warn('HistoryStore', 'updateHistoryProgress called with no id')
      return
    }
    const cleanPayload = Object.fromEntries(
        Object.entries(payload).filter(([, value]) => value !== undefined)
    )
    const previous = get().history.find(item => item.id === id)
      || (get().selectedCheck?.id === id ? get().selectedCheck : null)
    const becameTerminal = ACTIVE_CHECK_STATUSES.includes(previous?.status)
      && TERMINAL_CHECK_STATUSES.includes(cleanPayload.status)
    set(state => {
      const nextCache = { ...state.detailCache }
      // Invalidate cached detail when progress/status changes for this check.
      if (nextCache[id] && (
          cleanPayload.status !== undefined ||
          cleanPayload.processed_refs !== undefined ||
          cleanPayload.results !== undefined
      )) {
        delete nextCache[id]
      }

      return {
        history: state.history.map(h => h.id === id ? { ...h, ...cleanPayload } : h),
        selectedCheck: state.selectedCheck?.id === id ? { ...state.selectedCheck, ...cleanPayload } : state.selectedCheck,
        detailCache: nextCache,
      }
    })
    if (becameTerminal) {
      // Finish the current WebSocket batch before capturing the refresh guard.
      return Promise.resolve().then(() => get().refreshTerminalCheck(id))
    }
  },

  mergeHistoryScanReferences: (id, packets) => {
    if (!id) return
    const merge = item => item?.id === id && ACTIVE_CHECK_STATUSES.includes(item.status)
      ? { ...item, results: mergeScanReferences(item.results, packets) } : item
    set(state => {
      const detailCache = { ...state.detailCache }
      delete detailCache[id]
      return { history: state.history.map(merge), selectedCheck: merge(state.selectedCheck), detailCache }
    })
  },

  // Update a single reference result within a history item (for concurrent session updates)
  updateHistoryReference: (checkId, refIndex, refData, { replace = false } = {}) => {
    if (!checkId || refIndex < 0) {
      logger.warn('HistoryStore', 'updateHistoryReference called with invalid args', { checkId, refIndex })
      return
    }

    const upsertReference = (item) => {
      if (!item) return item
      // Only a live scan uses the announced total to reserve pending slots.
      // A saved check may have fewer actual results than its reported total.
      const liveTotal = ACTIVE_CHECK_STATUSES.includes(item.status) ? item.total_refs || 0 : 0
      const size = Math.max(item.results?.length || 0, liveTotal, refIndex + 1)
      const newResults = Array.from({ length: size }, (_, index) => item.results?.[index] || { index, status: 'pending' })
      const existingIndex = newResults[refIndex]?.index
      newResults[refIndex] = {
        ...(replace ? {} : newResults[refIndex]),
        ...refData,
        // Historical checks may carry 1-based citation indices. Preserve the
        // server identity instead of replacing it with the array position.
        index: refData?.index ?? existingIndex ?? refIndex,
      }
      return { ...item, results: newResults }
    }

    set(state => {
      const nextCache = { ...state.detailCache }
      delete nextCache[checkId]

      // Update in history array
      const newHistory = state.history.map(h => {
        if (h.id !== checkId) return h
        return upsertReference(h)
      })

      // Update in selectedCheck if it matches
      let newSelectedCheck = state.selectedCheck
      if (state.selectedCheck?.id === checkId) {
        newSelectedCheck = upsertReference(state.selectedCheck)
      }

      return {
        history: newHistory,
        selectedCheck: newSelectedCheck,
        // A later navigation must not resurrect the pre-verification row from
        // the short-lived detail cache.
        detailCache: nextCache,
      }
    })
  },

  replaceHistoryReference: (checkId, reference, findPosition) => {
    const replace = item => {
      if (String(item?.id) !== String(checkId) || !Array.isArray(item.results)) return item
      const position = findPosition(item.results)
      if (position < 0) {
        // The first result of a reference the cancelled check never checked.
        const moved = withFirstReferenceCheck(item, reference)
        return moved ? withReferenceCounts({
          ...item, unchecked_references: moved.unchecked_references, processed_refs: moved.results.length,
        }, moved.results) : item
      }
      const results = item.results.slice()
      results[position] = typeof reference === 'function' ? reference(results[position]) : reference
      return withReferenceCounts(item, results)
    }

    referenceMutationVersions.set(String(checkId), referenceMutationVersion(checkId) + 1)
    set(state => {
      const detailCache = { ...state.detailCache }
      delete detailCache[checkId]
      return {
        history: state.history.map(replace),
        selectedCheck: replace(state.selectedCheck),
        detailCache,
      }
    })
  },

  updateCheckCitationOrder: (checkId, report) => {
    const update = item => item?.id === checkId ? { ...item, citation_order: report } : item
    set(state => {
      const cached = state.detailCache[checkId]
      return {
        history: state.history.map(update),
        selectedCheck: update(state.selectedCheck),
        detailCache: cached
          ? { ...state.detailCache, [checkId]: { ...cached, check: update(cached.check) } }
          : state.detailCache,
      }
    })
  },

  updateCheckReferenceLists: (checkId, referenceLists) => {
    const update = item => item?.id === checkId ? { ...item, reference_lists: referenceLists } : item
    set(state => {
      const detailCache = { ...state.detailCache }
      delete detailCache[checkId]
      return { history: state.history.map(update), selectedCheck: update(state.selectedCheck), detailCache }
    })
  },

  deleteCheck: async (id) => {
    if (id === -1) {
      // Drop the placeholder locally
      set(state => ({
        history: state.history.filter(h => h.id !== -1),
        selectedCheckId: state.selectedCheckId === -1 ? null : state.selectedCheckId,
        selectedCheck: state.selectedCheckId === -1 ? null : state.selectedCheck,
      }))
      return
    }
    try {
      logger.info('HistoryStore', `Deleting check ${id}`)
      await api.deleteCheck(id)

      let autoSelectedId = null
      set(state => {
        const deletedIndex = state.history.findIndex(h => h.id === id)
        const newHistory = state.history.filter(h => h.id !== id)
        const wasSelected = state.selectedCheckId === id

        // If the deleted item was selected, select the next item in the list
        // (the one that was below it, i.e. the next oldest)
        let newSelectedCheckId = wasSelected ? null : state.selectedCheckId
        let newSelectedCheck = wasSelected ? null : state.selectedCheck

        // A check opened from its batch can lie outside the recent rows. It
        // has no neighbour there: the selection is cleared, not moved.
        if (wasSelected && deletedIndex >= 0 && newHistory.length > 0) {
          const hasPlaceholder = newHistory.some(h => h.id === -1)
          if (!hasPlaceholder) {
            // Select the item at the same position (next oldest), or last if at end
            const nextIndex = Math.min(deletedIndex, newHistory.length - 1)
            const nextItem = newHistory[nextIndex]
            newSelectedCheckId = nextItem.id
            newSelectedCheck = nextItem
            autoSelectedId = nextItem.id
          }
        }

        const batch = state.selectedBatch
        return {
          history: newHistory,
          detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => key !== String(id))),
          selectedCheckId: newSelectedCheckId,
          selectedCheck: newSelectedCheck,
          // The shown batch must not offer the deleted document any longer.
          ...(batch?.checks?.some(member => member.id === id)
            ? { selectedBatch: { ...batch, checks: batch.checks.filter(member => member.id !== id) } } : {}),
        }
      })

      // If a new check was auto-selected, fetch its full details
      if (autoSelectedId != null && autoSelectedId !== -1) {
        await get().selectCheck(autoSelectedId, { force: true })
      }

      logger.info('HistoryStore', 'Check deleted')
    } catch (error) {
      logger.error('HistoryStore', 'Failed to delete check', error)
      throw error
    }
  },

  // Forget checks that a batch action has deleted on the server: their rows,
  // cached details and batch membership, and an open check that is gone. A
  // check that could not be deleted keeps its place and stays open.
  discardChecks: (ids) => {
    const gone = new Set(ids)
    if (!gone.size) return
    if (gone.has(get().selectedCheckId)) ++checkSelectionVersion
    set(state => {
      const batch = state.selectedBatch
      return {
        history: state.history.filter(item => !gone.has(item.id)),
        detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => !gone.has(Number(key)))),
        ...(batch?.checks ? { selectedBatch: { ...batch, checks: batch.checks.filter(member => !gone.has(member.id)) } } : {}),
        ...(gone.has(state.selectedCheckId)
          ? { selectedCheckId: null, selectedCheck: null, isLoadingDetail: false, detailError: false, detailErrorStatus: null } : {}),
      }
    })
  },

  addToHistory: (check) => {
    logger.info('HistoryStore', 'Adding check to history', { id: check.id })
    set(state => ({
      // Remove placeholder when a real check is added
      history: [check, ...state.history.filter(h => h.id !== -1 && h.id !== check.id)],
      // Keep placeholderAdded true so placeholder doesn't auto-appear; user must click "New SourceVerify" button
    }))
  },

  ensureNewRefcheckItem: () => {
    set(state => {
      const exists = state.history.some(h => h.id === -1)
      if (exists) return { ...state, placeholderAdded: true }
      const placeholder = {
        id: -1,
        paper_title: 'New SourceVerify',
        paper_source: '',
        custom_label: null,
        timestamp: null,
        total_refs: 0,
        errors_count: 0,
        warnings_count: 0,
        suggestions_count: 0,
        unverified_count: 0,
        llm_provider: null,
        llm_model: null,
        status: 'idle',
        source_type: 'url',
        placeholder: true,
      }
      return { history: [placeholder, ...state.history], placeholderAdded: true }
    })
  },

  updateHistoryItemTitle: (id, paper_title) => {
    logger.info('HistoryStore', `Updating title for ${id}`, { paper_title })
    set(state => ({
      detailCache: Object.fromEntries(Object.entries(state.detailCache).filter(([key]) => key !== String(id))),
      history: state.history.map(h =>
          h.id === id ? { ...h, paper_title } : h
      ),
      selectedCheck: state.selectedCheck?.id === id
          ? { ...state.selectedCheck, paper_title }
          : state.selectedCheck
    }))
  },
}))


