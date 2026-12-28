import { useEffect, useMemo, useRef, useState } from 'react'
import {
  addReferenceToCheck,
  moveReferenceReviewList,
  removeReferenceFromCheck,
  restoreReferenceToCheck,
  suggestAlternativeReference,
  startReferenceSearch,
  startReferenceVerification,
  cancelReferenceSearch,
} from '../utils/api'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useCheckStore } from '../stores/useCheckStore'
import { useKeyStore } from '../stores/useKeyStore'
import { patchCompletedReference, referenceSearchKey, useReferenceSearchStore } from '../stores/useReferenceSearchStore'
import { referenceMatchesIdentity, referenceRowIdentity, toApiReferenceId } from '../utils/referenceIdentity'

const EMPTY_NEW = { title: '', authors: '', year: '', doi: '', arxiv_id: '' }
const TERMINAL_CHECK_STATUSES = new Set(['completed', 'cancelled', 'error'])
const canEditSavedBibliography = ({ selectedCheckId, selectedCheck }, checkId) =>
  checkId > 0 && selectedCheckId === checkId && selectedCheck?.id === checkId && TERMINAL_CHECK_STATUSES.has(selectedCheck.status)
const toRemovalSnapshot = ({ reference, position }) => ({
  ...reference, _stashKey: reference.ref_uid, _originalPosition: position,
})

// Add/remove an ident from a Set state without mutating the previous value
// (zustand-style immutable update so React re-renders pick it up).
const enterBusy = (setter, ident) =>
    setter(prev => {
      const next = new Set(prev)
      next.add(ident)
      return next
    })
const leaveBusy = (setter, ident) =>
    setter(prev => {
      const next = new Set(prev)
      next.delete(ident)
      return next
    })

const findReferencePosition = (list, target, fallbackPosition = -1) => {
  const refs = Array.isArray(list) ? list : []
  if (target?.ref_uid != null && String(target.ref_uid) !== '') {
    const byUid = refs.findIndex(ref => String(ref?.ref_uid || '') === String(target.ref_uid))
    if (byUid >= 0) return byUid
  }
  if (target?.id != null && String(target.id) !== '') {
    const byId = refs.findIndex(ref => ref?.id != null && String(ref.id) === String(target.id))
    if (byId >= 0) return byId
  }
  if (target?.index != null && String(target.index) !== '') {
    const indexHits = refs
        .map((ref, index) => [ref, index])
        .filter(([ref]) => ref?.index != null && String(ref.index) === String(target.index))
    if (indexHits.length === 1) return indexHits[0][1]
    if (indexHits.length > 1 && target?.title) {
      const title = String(target.title).trim().toLocaleLowerCase()
      const titledHit = indexHits.find(([ref]) => (
        String(ref?.title || '').trim().toLocaleLowerCase() === title
      ))
      if (titledHit) return titledHit[1]
    }
  }
  if (target?.title) {
    const title = String(target.title).trim().toLocaleLowerCase()
    const hits = refs
        .map((ref, index) => [ref, index])
        .filter(([ref]) => String(ref?.title || '').trim().toLocaleLowerCase() === title)
    if (hits.length === 1) return hits[0][1]
  }
  return fallbackPosition >= 0 && fallbackPosition < refs.length ? fallbackPosition : -1
}

export default function useReferenceActions() {
  const selectedCheckId = useHistoryStore(s => s.selectedCheckId)
  const canRemoveOrRestore = useHistoryStore(s => canEditSavedBibliography(s, s.selectedCheckId))
  const referenceSearches = useReferenceSearchStore(state => state.operations)
  const registerReferenceSearch = useReferenceSearchStore(state => state.register)
  // Per-action in-flight tracking, so Re-verify, Suggest alternative, and Remove on the same row
  // don't clobber each other's busy
  // indicators when the user fires them concurrently (#18). Each Set
  // holds the row idents currently running that action.
  // Map each row to the re-verification action currently running. Keeping the
  // action type lets the card explain whether it is re-extracting the document
  // or searching all configured databases.
  const [reverifyBusy, setReverifyBusy] = useState(() => new Map())
  const [suggestBusy, setSuggestBusy] = useState(() => new Set())
  const [removeBusy, setRemoveBusy] = useState(() => new Set())
  const [moveBusy, setMoveBusy] = useState(() => new Set())
  // Global busy slot: '__add__' while Add-reference is in flight,
  // '__restore__' during Undo, null otherwise. Kept separate from the
  // per-row sets so per-row ops survive a parallel Undo.
  const [globalBusy, setGlobalBusy] = useState(null)
  const [showAdd, setShowAdd] = useState(false)
  const [newRef, setNewRef] = useState(EMPTY_NEW)
  const [suggestFor, setSuggestFor] = useState(null)
  const latestSuggestRef = useRef(null)
  const savedRemovals = useHistoryStore(s => s.selectedCheck?.id === selectedCheckId
    ? s.selectedCheck?.removed_references : undefined)
  const [hiddenRemovals, setHiddenRemovals] = useState([])
  const removedRefs = useMemo(() => (savedRemovals || []).slice().reverse().map(toRemovalSnapshot)
      .filter(snapshot => !hiddenRemovals.includes(snapshot._stashKey)),
    [savedRemovals, hiddenRemovals])

  useEffect(() => {
    setHiddenRemovals([])
    setSuggestFor(null)
    latestSuggestRef.current = null
  }, [selectedCheckId])

  const reloadCheck = async () => {
    if (!selectedCheckId || useHistoryStore.getState().selectedCheckId !== selectedCheckId) return
    // Force refetch — the store short-circuits same-id selects, but after an
    // Apply Fix / Re-verify we need the freshly-updated reference list so the
    // HealthBadge + Summary tiles recompute against the new statuses.
    await useHistoryStore.getState().selectCheck?.(selectedCheckId, { force: true })
  }

  const handleAddRef = async (override) => {
    if (!selectedCheckId) return null
    setGlobalBusy('__add__')
    // Accept an optional override patch so callers can pass in fields
    // that the parent's `newRef` state hasn't received yet (the "Add by
    // DOI" panel resolves a DOI on click — setNewRef is async, so by
    // the time handleAddRef reads its closure of `newRef`, the new DOI
    // hasn't landed yet. The override merges deterministically over the
    // closure's `newRef`, closing that race).
    const eff = { ...newRef, ...(override || {}) }
    try {
      const res = await addReferenceToCheck(selectedCheckId, {
        title: (eff.title || '').trim() || null,
        authors: (eff.authors || '').trim()
            ? eff.authors.split(',').map(s => s.trim()).filter(Boolean)
            : null,
        year: eff.year ? parseInt(eff.year, 10) : null,
        doi: (eff.doi || '').trim() || null,
        arxiv_id: (eff.arxiv_id || '').trim() || null,
      })
      const addedId = res?.data?.id ?? res?.data?.reference?.id ?? null
      setShowAdd(false)
      setNewRef(EMPTY_NEW)
      // Kick off live re-verification on the new ref so the UI doesn't
      // sit on a permanent 'pending'.
      if (addedId != null) {
        try {
          const verification = await startReferenceVerification(selectedCheckId, String(addedId))
          registerReferenceSearch(verification.data)
        } catch {
          /* server may not support it yet; reload still surfaces the row */
        }
      }
      await reloadCheck()
      return addedId
    } catch (e) {
      // R17 (G3) — the backend rejects a duplicate with 409 and a friendly
      // top-level envelope ({duplicate, existing_index, message}). Surface
      // "already reference [N]" instead of a generic "Add failed".
      const r = e?.response
      if (r?.status === 409 && r?.data?.duplicate) {
        alert(r.data.message || `Already reference [${r.data.existing_index}] in this check.`)
        return null
      }
      alert(e?.response?.data?.detail || e?.message || 'Add failed')
      return null
    } finally {
      setGlobalBusy(null)
    }
  }

  // Resolves to the undo snapshot when the reference was removed, else null.
  const handleRemoveRef = async (ref, i) => {
    if (!canEditSavedBibliography(useHistoryStore.getState(), selectedCheckId)) return null
    const ident = referenceRowIdentity(ref, i)
    const apiRefId = toApiReferenceId(ref, i)
    enterBusy(setRemoveBusy, ident)
    const liveCheck = useCheckStore.getState()
    const storeRefs = liveCheck.currentCheckId === selectedCheckId ? liveCheck.references || [] : []
    const savedCheck = useHistoryStore.getState().selectedCheck
    const savedRefs = savedCheck?.id === selectedCheckId ? savedCheck.results || [] : []
    let originalPosition = findReferencePosition(savedRefs.length ? savedRefs : storeRefs, ref, i)
    if (originalPosition === -1) originalPosition = typeof i === 'number' ? i : 0
    // Optimistically drop from the live checkStore feed. When the user
    // is viewing the active check, displayRefs comes from checkStore,
    // not from selectedCheck.results — without this, the row stays
    // visible and the health badge doesn't move until they navigate
    // away and back.
    const removedFromStore = storeRefs.find((r, idx) => referenceMatchesIdentity(r, idx, ident))
    const removedFromHistory = savedRefs.find((r, idx) => referenceMatchesIdentity(r, idx, ident))
    if (liveCheck.currentCheckId === selectedCheckId) liveCheck.removeReference(ident)
    // Also drop it from the historical-view source so the badge/list move
    // immediately when displayRefs reads selectedCheck.results (not checkStore).
    useHistoryStore.getState().optimisticRemoveReference?.(ident)
    try {
      const { data } = await removeReferenceFromCheck(selectedCheckId, apiRefId)
      useHistoryStore.getState().removeHistoryReference(selectedCheckId, ident)
      const removal = data?.removed_reference
      if (removal && useHistoryStore.getState().selectedCheckId === selectedCheckId) {
        setHiddenRemovals(prev => prev.filter(key => key !== removal.reference.ref_uid))
      }
      await reloadCheck()
      return removal ? toRemovalSnapshot(removal) : null
    } catch (e) {
      // Server rejected the delete — put the ref back so the optimistic
      // remove doesn't strand the UI in a worse state than it started.
      if (removedFromStore && useCheckStore.getState().currentCheckId === selectedCheckId) {
        useCheckStore.getState().restoreReference(removedFromStore, storeRefs.indexOf(removedFromStore))
      }
      if (removedFromHistory) useHistoryStore.getState().restoreHistoryReference(selectedCheckId, removedFromHistory, originalPosition)
      alert(e?.response?.data?.detail || e?.message || 'Remove failed')
      return null
    } finally {
      leaveBusy(setRemoveBusy, ident)
    }
  }

  const handleRestoreRef = async (snapshot) => {
    if (!snapshot?.ref_uid || !canEditSavedBibliography(useHistoryStore.getState(), selectedCheckId)) return false
    setGlobalBusy('__restore__')
    try {
      const { data } = await restoreReferenceToCheck(selectedCheckId, 'uid:' + snapshot.ref_uid)
      const liveCheck = useCheckStore.getState()
      if (liveCheck.currentCheckId === selectedCheckId &&
          !liveCheck.references.some(ref => ref.ref_uid === data.reference.ref_uid)) {
        liveCheck.restoreReference(data.reference, data.position)
      }
      useHistoryStore.getState().restoreHistoryReference(selectedCheckId, data.reference, data.position)
      await reloadCheck()
      return true
    } catch (e) {
      alert(e?.response?.data?.detail || e?.message || 'Restore failed')
      return false
    } finally {
      setGlobalBusy(null)
    }
  }

  const clearRemovedRefs = () => setHiddenRemovals(removedRefs.map(ref => ref._stashKey).concat(hiddenRemovals))

  const handleSuggestAlt = async (ref, i) => {
    if (!selectedCheckId) return
    const ident = referenceRowIdentity(ref, i)
    const apiRefId = toApiReferenceId(ref, i)
    enterBusy(setSuggestBusy, ident)
    latestSuggestRef.current = ident
    try {
      const response = await suggestAlternativeReference(selectedCheckId, apiRefId)
      if (latestSuggestRef.current === ident) {
        setSuggestFor({ ref_id: ident, check_id: selectedCheckId, api_ref_id: apiRefId, candidates: response.data?.candidates || [] })
      }
    } catch (error) {
      alert(error?.response?.data?.detail || error?.message || 'Suggest failed')
    } finally {
      leaveBusy(setSuggestBusy, ident)
    }
  }

  const handleReverify = async (ref, i, opts = {}, { throwOnError = false } = {}) => {
    if (!selectedCheckId) return
    const ident = referenceRowIdentity(ref, i)
    const apiRefId = toApiReferenceId(ref, i)
    const action = opts.use_authenticated_browser
      ? 'authenticated'
      : opts.restore_extracted
      ? 'restore-extracted'
      : opts.manual_edit
        ? 'manual-edit'
        : opts.force_all_databases
          ? 'all-databases'
          : 'verify'
    setReverifyBusy(prev => {
      const next = new Map(prev)
      next.set(ident, action)
      return next
    })
    try {
      const response = await startReferenceVerification(selectedCheckId, apiRefId, {
        ...opts,
        expected_id: ref?.id ?? null,
        expected_index: ref?.index ?? null,
        expected_title: ref?.title ?? null,
      })
      registerReferenceSearch(response.data)
      return response.data
    } catch (e) {
      if (throwOnError) throw e
      alert(e?.response?.data?.detail || e?.message || 'Re-verify failed')
      return null
    } finally {
      setReverifyBusy(prev => {
        const next = new Map(prev)
        next.delete(ident)
        return next
      })
    }
  }

  const handleReverifyAllDatabases = async (ref, i) => {
    if (!selectedCheckId) return null
    const ident = referenceRowIdentity(ref, i)
    setReverifyBusy(prev => new Map(prev).set(ident, 'all-databases'))
    try {
      const keyStore = useKeyStore.getState()
      const response = await startReferenceSearch(selectedCheckId, toApiReferenceId(ref, i), {
        expected_id: ref?.id ?? null,
        expected_index: ref?.index ?? null,
        expected_title: ref?.title ?? null,
        semantic_scholar_api_key: keyStore.getKey('semantic_scholar'),
        google_books_api_key: keyStore.getKey('google_books'),
        paperclip_api_key: keyStore.getKey('paperclip'),
      })
      registerReferenceSearch(response.data)
      return response.data
    } catch (e) {
      alert(e?.response?.data?.detail || e?.message || 'Search could not be started')
      return null
    } finally {
      setReverifyBusy(prev => {
        const next = new Map(prev)
        next.delete(ident)
        return next
      })
    }
  }

  const handleMoveReviewList = async (ref, i, destination) => {
    if (!selectedCheckId) return
    const ident = referenceRowIdentity(ref, i)
    const referenceKey = toApiReferenceId(ref, i)
    enterBusy(setMoveBusy, ident)
    try {
      const { data } = await moveReferenceReviewList(selectedCheckId, referenceKey, destination)
      patchCompletedReference({ check_id: selectedCheckId, reference_key: referenceKey }, data.reference, {
        reviewMove: true,
      })
    } catch (error) {
      alert(error?.response?.data?.detail || error?.message || 'The reference could not be moved.')
    } finally {
      leaveBusy(setMoveBusy, ident)
    }
  }

  const getReferenceSearchOperation = (ref, i) => {
    if (!selectedCheckId) return null
    const identity = referenceRowIdentity(ref, i)
    const direct = referenceSearches[referenceSearchKey(selectedCheckId, identity)]
    if (direct) return direct

    // Backward compatibility for an operation started by the previous
    // position-keyed implementation and recovered after a frontend reload.
    const historyRefs = useHistoryStore.getState().selectedCheck?.results
    const currentRefs = useCheckStore.getState().references
    const sourceRefs = Array.isArray(historyRefs) && historyRefs.length ? historyRefs : currentRefs
    const position = findReferencePosition(sourceRefs, ref, i)
    return position < 0
      ? null
      : referenceSearches[referenceSearchKey(selectedCheckId, `pos:${position}`)] || null
  }

  const handleCancelReferenceSearch = async (operation) => {
    if (!operation?.operation_id) return
    try {
      await cancelReferenceSearch(operation.operation_id)
      useReferenceSearchStore.getState().register({ ...operation, status: 'cancelling' })
    } catch (e) {
      alert(e?.response?.data?.detail || e?.message || 'Cancellation failed')
    }
  }

  const handleEditMetadata = async (ref, i, overrides, options) =>
      handleReverify(ref, i, {
        overrides,
        manual_edit: true,
        force_all_databases: true,
      }, options)

  const handleRestoreExtractedMetadata = async (ref, i) =>
      handleReverify(ref, i, {
        restore_extracted: true,
        force_all_databases: true,
      })

  // Back-compat: a few callers (AddReferencePanel) still expect a single
  // `busyKey` string. Map the global slot onto it so '__add__'/'__restore__'
  // sentinels keep working without touching those components.
  const busyKey = globalBusy

  const getReverifyAction = (ident) => reverifyBusy.get(String(ident)) || null
  const isReverifying = (ident) => !!getReverifyAction(ident)
  const isSuggesting = (ident) => suggestBusy.has(String(ident))
  const isRemoving = (ident) => removeBusy.has(String(ident))
  const isMoving = (ident) => moveBusy.has(String(ident))

  return {
    selectedCheckId,
    canRemoveOrRestore,
    busyKey,
    globalBusy,
    // The shown list is ahead of the server while a removal or its undo is on the way.
    changingList: removeBusy.size > 0 || globalBusy === '__restore__',
    showAdd,
    setShowAdd,
    newRef,
    setNewRef,
    suggestFor,
    setSuggestFor,
    handleAddRef,
    handleRemoveRef,
    handleSuggestAlt,
    handleReverify,
    handleReverifyAllDatabases,
    handleMoveReviewList,
    getReferenceSearchOperation,
    handleCancelReferenceSearch,
    handleEditMetadata,
    handleRestoreExtractedMetadata,
    removedRefs,
    handleRestoreRef,
    clearRemovedRefs,
    getReverifyAction,
    isReverifying,
    isSuggesting,
    isRemoving,
    isMoving,
  }
}
