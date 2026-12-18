import { useCallback } from 'react'
import { create } from 'zustand'

// Correction decisions, undo snapshots and in-flight flags for the selected
// check. Corrections and Document review render separate CorrectionsView
// instances; sharing this state keeps an Apply/Edit/Reject made in one visible
// (and undoable) in the other and prevents parallel re-checks of one reference.
// Only the latest check is kept, so switching checks starts fresh.
const EMPTY = Object.freeze({})
const fresh = checkId => ({ checkId: checkId ?? null, decisions: {}, snapshots: {}, pending: {} })
const sameCheck = (a, b) => String(a ?? '') === String(b ?? '')

export const useCorrectionDecisionsStore = create(set => ({
  ...fresh(null),
  update: (checkId, field, updater) => set(state => {
    const base = sameCheck(state.checkId, checkId) ? state : fresh(checkId)
    const value = typeof updater === 'function' ? updater(base[field]) : updater
    return { ...base, [field]: value }
  }),
  reset: () => set(fresh(null)),
}))

export function useSharedCorrectionState(checkId, field) {
  const value = useCorrectionDecisionsStore(s => (sameCheck(s.checkId, checkId) ? s[field] : EMPTY))
  const update = useCorrectionDecisionsStore(s => s.update)
  const setValue = useCallback(updater => update(checkId, field, updater), [update, checkId, field])
  return [value, setValue]
}
