import { useState } from 'react'
import { decideReferenceWarning, verifyReferenceInCheck } from '../utils/api'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useCheckStore } from '../stores/useCheckStore'
import { referenceRowIdentity, toApiReferenceId } from '../utils/referenceIdentity'
import { useSharedCorrectionState } from '../stores/useCorrectionDecisionsStore'
import { previewCorrection, reconcileCorrectionResponse, snapshotCorrectionFields } from '../utils/correctionFields'
import { logger } from '../utils/logger'

// User-facing texts for failed Apply / Restore requests, kept in one
// place so they can be localized together. Raw transport or server errors
// (axios "timeout of 90000ms exceeded", tracebacks) only go to the log.
export const CORRECTION_ERROR_MESSAGES = {
  timeout: 'Verification is taking too long. Please try again.',
  connection: 'The connection was interrupted. Please try again.',
  server: 'The server could not update this reference. Please try again.',
  fallback: 'The reference could not be updated. Please try again.',
}

// Thrown by this hook itself; its message is already written for the user.
class CorrectionResponseError extends Error {}

// Client-side axios timeouts plus gateway/proxy timeouts (408, 504).
const isTimeout = (error) => error?.code === 'ETIMEDOUT'
  || (error?.code === 'ECONNABORTED' && /timeout/i.test(String(error?.message || '')))
  || error?.response?.status === 408 || error?.response?.status === 504

export function correctionErrorMessage(error) {
  if (error instanceof CorrectionResponseError) return error.message
  if (isTimeout(error)) return CORRECTION_ERROR_MESSAGES.timeout
  const status = error?.response?.status
  const detail = error?.response?.data?.detail
  // Client-side rejections (e.g. stale source, 409) carry a deliberate,
  // readable detail from the backend; 5xx details may be internal.
  if (!(status >= 500) && typeof detail === 'string' && detail.trim()) return detail
  if (status >= 500) return CORRECTION_ERROR_MESSAGES.server
  if (!status && (error?.request || error?.isAxiosError)) return CORRECTION_ERROR_MESSAGES.connection
  return CORRECTION_ERROR_MESSAGES.fallback
}

// Locate the same logical reference without ever comparing one row's `id`
// against another row's `index`. Numeric ids and citation indices frequently
// overlap (for example id=14 on citation index=15), and coalescing the two
// identities caused a warning decision for one row to overwrite its neighbour.
// A known ref_uid is the only identity that survives renumbering: when that
// row is gone (removed while a request was pending), no other row may match.
export const findReferencePosition = (list, target, fallbackPos = -1) => {
  const refs = Array.isArray(list) ? list : []
  if (target?.ref_uid != null && String(target.ref_uid) !== '') {
    return refs.findIndex(ref => String(ref?.ref_uid || '') === String(target.ref_uid))
  }
  if (target?.id != null && String(target.id) !== '') {
    const byId = refs.findIndex(item => item?.id != null && String(item.id) === String(target.id))
    if (byId >= 0) return byId
  }
  if (target?.index != null && String(target.index) !== '') {
    const byIndex = refs.findIndex(item => item?.index != null && String(item.index) === String(target.index))
    if (byIndex >= 0) return byIndex
  }
  const title = String(target?.title || '').trim().toLowerCase()
  if (title) {
    const hits = refs
      .map((item, pos) => ({ item, pos }))
      .filter(({ item }) => String(item?.title || '').trim().toLowerCase() === title)
    if (hits.length === 1) return hits[0].pos
  }
  return fallbackPos >= 0 && fallbackPos < refs.length ? fallbackPos : -1
}

/**
 * Apply / restore / reject a suggested correction for one reference.
 * Shared by the Corrections overview and the check-detail reference card so
 * a decision made in one is visible (and undoable) in the other.
 */
export default function useCorrectionActions(selectedCheckId) {
  // Original cited fields supply the Restore request; the store's full
  // _pre_correction snapshot also keeps undo available across tab changes.
  const [correctionErrors, setCorrectionErrors] = useState({})
  const [decisions, setDecisions] = useSharedCorrectionState(selectedCheckId, 'decisions')
  const [originalSnapshots, setOriginalSnapshots] = useSharedCorrectionState(selectedCheckId, 'snapshots')
  const [correctionPending, setCorrectionPending] = useSharedCorrectionState(selectedCheckId, 'pending')
  const keyFor = (ref, i) => referenceRowIdentity(ref, i)

  const setDecision = (k, payload) => {
    setDecisions(prev => {
      const next = { ...prev }
      if (payload === null) delete next[k]
      else next[k] = payload
      return next
    })
  }

  // Snapshot the ref's pre-fix metadata so the "↺ Restore" button can
  // roll it back. Idempotent — the first snapshot wins, so re-applying
  // a fix doesn't overwrite the original cited values.
  const snapshotIfMissing = (k, ref) => {
    setOriginalSnapshots(prev => {
      if (prev[k]) return prev
      return {
        ...prev,
        [k]: snapshotCorrectionFields(ref.cited_metadata || ref, true),
      }
    })
  }

  const commitCorrectionResponse = (ref, updated, restoring = false) => {
    const requestedUid = String(ref.ref_uid ?? '')
    const returnedUid = String(updated.ref_uid ?? '')
    if (requestedUid && returnedUid && requestedUid !== returnedUid) {
      throw new CorrectionResponseError('The server returned a different reference. Please try again.')
    }
    const target = returnedUid ? { ...ref, ref_uid: returnedUid } : ref
    const response = requestedUid && !returnedUid ? { ...updated, ref_uid: requestedUid } : updated
    const findPosition = refs => findReferencePosition(refs, target)
    const checkStore = useCheckStore.getState()
    const currentRefs = checkStore.references || []
    const currentPos = findPosition(currentRefs)
    const withUndo = previous => reconcileCorrectionResponse(
      restoring ? previous : previewCorrection(previous, {}), response, restoring,
    )
    if (currentPos >= 0 && String(checkStore.currentCheckId) === String(selectedCheckId)) {
      checkStore.updateReference(currentPos, withUndo(currentRefs[currentPos]), { replace: true })
    }
    useHistoryStore.getState().replaceHistoryReference(selectedCheckId, withUndo, findPosition)
  }

  // Show a server-confirmed reference in the live and the history view.
  const commitVerdict = (ref, updated) => {
    const checkStore = useCheckStore.getState()
    const currentRefs = checkStore.references || []
    const currentPos = findReferencePosition(currentRefs, ref)
    if (currentPos >= 0 && String(checkStore.currentCheckId) === String(selectedCheckId)) {
      checkStore.updateReference(currentPos, updated, { replace: true })
    }
    useHistoryStore.getState().replaceHistoryReference(selectedCheckId, updated, refs => findReferencePosition(refs, ref))
  }

  const setCorrectionError = (k, error) => {
    logger.warn('Corrections', 'Correction request failed', {
      code: error?.code ?? null, status: error?.response?.status ?? null, message: error?.message ?? String(error),
    })
    setCorrectionErrors(prev => ({ ...prev, [k]: correctionErrorMessage(error) }))
  }

  // When the user accepts a correction we trigger a live re-verify so
  // the badge / status updates without waiting for a full re-run.
  const applyAndReverify = async (ref, i) => {
    const k = keyFor(ref, i)
    if (correctionPending[k]) return
    snapshotIfMissing(k, ref)
    if (!selectedCheckId) {
      setDecision(k, { status: 'applied' })
      return
    }
    setCorrectionPending(prev => ({ ...prev, [k]: true }))
    setCorrectionErrors(prev => ({ ...prev, [k]: null }))
    if (selectedCheckId) {
      const apiRefId = toApiReferenceId(ref, i)
      try {
        const response = await verifyReferenceInCheck(selectedCheckId, apiRefId, {
          apply_correction: true,
          expected_id: ref?.id ?? null,
          expected_index: ref?.index ?? null,
          expected_title: ref?.title ?? null,
        })
        const updated = response?.data?.reference
        if (!updated) throw new CorrectionResponseError('The server returned no updated reference. Please try again.')
        commitCorrectionResponse(ref, updated)
        setDecision(k, { status: 'applied' })
      } catch (error) {
        setCorrectionError(k, error)
      } finally {
        setCorrectionPending(prev => ({ ...prev, [k]: false }))
      }
    }
  }

  // Roll an applied fix back to the pre-fix snapshot. Re-runs the
  // verifier against the original cited values so the badge / status
  // returns to what it was before the user accepted the fix. No-op when
  // we don't have a snapshot (e.g. user typed an edit without first
  // accepting, or the snapshot map was cleared on tab unmount).
  const restoreOriginal = async (ref, i) => {
    const k = keyFor(ref, i)
    if (correctionPending[k]) return false
    const snap = originalSnapshots[k] || (ref._pre_correction && snapshotCorrectionFields(
      ref._pre_correction.cited_metadata || ref._pre_correction, true,
    ))
    if (!snap) {
      // No snapshot — best we can do is drop the local decision so the
      // row falls back to its current (post-fix) DB state. The user
      // would need a full re-check to revert.
      setDecision(k, null)
      return true
    }
    if (!selectedCheckId) {
      setDecision(k, null)
      return true
    }
    setCorrectionPending(prev => ({ ...prev, [k]: true }))
    setCorrectionErrors(prev => ({ ...prev, [k]: null }))
    const apiRefId = toApiReferenceId(ref, i)
    try {
      const response = await verifyReferenceInCheck(selectedCheckId, apiRefId, {
        overrides: snap,
        expected_id: ref?.id ?? null,
        expected_index: ref?.index ?? null,
        expected_title: ref?.title ?? null,
      })
      const updated = response?.data?.reference
      if (!updated) throw new CorrectionResponseError('The server returned no restored reference. Please try again.')
      commitCorrectionResponse(ref, updated, true)
      setDecision(k, null)
    } catch (error) {
      setCorrectionError(k, error)
      return false
    } finally {
      setCorrectionPending(prev => ({ ...prev, [k]: false }))
    }
    // Drop the snapshot so a subsequent Apply Fix captures a fresh one.
    setOriginalSnapshots(prev => {
      const next = { ...prev }
      delete next[k]
      return next
    })
    return true
  }

  // Restore an accepted correction before recording a rejection.
  const rejectCorrection = async (ref, i, k) => {
    const prevStatus = decisions[k]?.status
    if (prevStatus === 'applied' || prevStatus === 'edited') {
      if (!await restoreOriginal(ref, i)) return
    }
    setDecision(k, { status: 'rejected' })

    const confirmation = (ref.warnings || []).find(w => w.requires_user_confirmation)
    if (confirmation && selectedCheckId) {
      try {
        const response = await decideReferenceWarning(
          selectedCheckId,
          toApiReferenceId(ref, i),
          {
            warning_type: confirmation.error_type || confirmation.warning_type,
            decision: 'dismissed',
            expected_id: ref?.id ?? null,
            expected_index: ref?.index ?? null,
            expected_title: ref?.title ?? null,
          },
        )
        const updated = response?.data?.reference
        if (updated) {
          // The live rows and the open detail may belong to another check by
          // now; their numbering says nothing about this check's reference.
          const checkStore = useCheckStore.getState()
          if (String(checkStore.currentCheckId) === String(selectedCheckId)) {
            const currentPos = findReferencePosition(checkStore.references || [], ref)
            if (currentPos >= 0) checkStore.updateReference(currentPos, updated)
          }
          const historyStore = useHistoryStore.getState()
          if (String(historyStore.selectedCheck?.id) === String(selectedCheckId)) {
            const historyPos = findReferencePosition(historyStore.selectedCheck.results || [], ref)
            if (historyPos >= 0) historyStore.updateHistoryReference(selectedCheckId, historyPos, updated)
          }
        }
      } catch {
        // Keep the local decision visible; the user can retry after reopening.
      }
    }
  }

  // Persist the user's verdict (kept_verified / kept_unverified / undo_kept).
  // The server replaces the whole row, so the stores replace it as well;
  // merging would keep a reverted user_verdict alive.
  const decideVerdict = async (ref, i, k, decision) => {
    setCorrectionPending(prev => ({ ...prev, [k]: true }))
    setCorrectionErrors(prev => ({ ...prev, [k]: null }))
    try {
      const response = await decideReferenceWarning(selectedCheckId, toApiReferenceId(ref, i), {
        decision,
        expected_id: ref?.id ?? null,
        expected_index: ref?.index ?? null,
        expected_title: ref?.title ?? null,
      })
      const updated = response?.data?.reference
      if (!updated) throw new CorrectionResponseError('The server returned no updated reference. Please try again.')
      commitVerdict(ref, updated)
      return true
    } catch (error) {
      setCorrectionError(k, error)
      return false
    } finally {
      setCorrectionPending(prev => ({ ...prev, [k]: false }))
    }
  }

  // The server snapshots the complete finding, including any confirmation
  // warning. Dismissing it in a separate request would break Undo and retries.
  const keepOriginal = async (ref, i, k, verdict) => {
    if (correctionPending[k]) return false
    if (!selectedCheckId) {
      setCorrectionErrors(prev => ({ ...prev, [k]: 'Wait until the check is saved, then try again.' }))
      return false
    }
    const saved = await decideVerdict(ref, i, k, 'kept_' + verdict)
    if (saved) setDecision(k, null)
    return saved
  }

  // Undo the verdict: the checker's finding returns and Keep original is offered again.
  const undoKeepOriginal = async (ref, i, k) => {
    if (correctionPending[k] || !selectedCheckId) return false
    const undone = await decideVerdict(ref, i, k, 'undo_kept')
    if (undone) setDecision(k, null)
    return undone
  }

  return {
    decisions, setDecisions, originalSnapshots, setOriginalSnapshots,
    correctionPending, setCorrectionPending, correctionErrors, setCorrectionErrors,
    keyFor, setDecision, applyAndReverify, restoreOriginal, rejectCorrection,
    keepOriginal, undoKeepOriginal,
  }
}
