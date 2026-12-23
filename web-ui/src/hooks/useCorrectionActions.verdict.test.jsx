import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import useCorrectionActions from './useCorrectionActions'
import { useCheckStore } from '../stores/useCheckStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useCorrectionDecisionsStore } from '../stores/useCorrectionDecisionsStore'
import { decideReferenceWarning } from '../utils/api'

vi.mock('../utils/api', () => ({ decideReferenceWarning: vi.fn(), verifyReferenceInCheck: vi.fn() }))

const flagged = {
  ref_uid: 'r1', id: 11, index: 1, title: 'Cited paper', status: 'error',
  errors: [{ error_type: 'year', error_details: 'Year mismatch' }], warnings: [],
}
const judged = verdict => ({
  ...flagged, status: verdict, errors: [], warnings: [], suggestions: [],
  user_verdict: { status: verdict, original: { status: 'error', errors: flagged.errors, warnings: [] } },
})

const seed = reference => {
  useCheckStore.setState({ references: [reference], currentCheckId: 5 })
  useHistoryStore.setState({
    selectedCheck: { id: 5, status: 'completed', results: [reference] },
    history: [{ id: 5, status: 'completed', results: [{ ref_uid: 'other' }, reference] }],
  })
}
const stored = () => [
  useCheckStore.getState().references[0],
  useHistoryStore.getState().selectedCheck.results[0],
  useHistoryStore.getState().history[0].results[1],
]

describe('useCorrectionActions keep original verdict', () => {
  beforeEach(() => {
    decideReferenceWarning.mockReset()
    useCorrectionDecisionsStore.getState().reset()
  })

  it.each(['verified', 'unverified'])('persists the %s verdict and shows the stored reference', async verdict => {
    seed(flagged)
    decideReferenceWarning.mockResolvedValue({ data: { reference: judged(verdict) } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.keepOriginal(flagged, 0, 'r1', verdict))

    expect(decideReferenceWarning).toHaveBeenCalledTimes(1)
    expect(decideReferenceWarning).toHaveBeenCalledWith(5, 'uid:r1', {
      decision: 'kept_' + verdict, expected_id: 11, expected_index: 1, expected_title: 'Cited paper',
    })
    for (const reference of stored()) {
      expect(reference.status).toBe(verdict)
      expect(reference.user_verdict.status).toBe(verdict)
      expect(reference.errors).toEqual([])
    }
    expect(result.current.correctionErrors.r1).toBeNull()
  })

  it('records the verdict without first dismissing the original confirmation warning', async () => {
    const candidate = { ...flagged, status: 'warning', errors: [], warnings: [{ error_type: 'possible_alternative', requires_user_confirmation: true }] }
    seed(candidate)
    decideReferenceWarning.mockResolvedValue({ data: { reference: judged('unverified') } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.keepOriginal(candidate, 0, 'r1', 'unverified'))

    expect(decideReferenceWarning.mock.calls.map(call => call[2].decision)).toEqual(['kept_unverified'])
    expect(stored()[0].user_verdict.status).toBe('unverified')
  })

  it('undoes the verdict and restores the checker finding without leftovers', async () => {
    seed(judged('verified'))
    decideReferenceWarning.mockResolvedValue({ data: { reference: flagged } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.undoKeepOriginal(judged('verified'), 0, 'r1'))

    expect(decideReferenceWarning).toHaveBeenCalledWith(5, 'uid:r1', expect.objectContaining({ decision: 'undo_kept' }))
    for (const reference of stored()) {
      expect(reference.status).toBe('error')
      expect(reference).not.toHaveProperty('user_verdict')
    }
    expect(result.current.decisions.r1).toBeUndefined()
  })

  it('keeps the reference unchanged and reports a readable error when saving fails', async () => {
    seed(flagged)
    decideReferenceWarning.mockRejectedValue({ response: { status: 409, data: { detail: 'The reference list changed. Refresh and try again.' } } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.keepOriginal(flagged, 0, 'r1', 'verified'))

    expect(stored()[0].status).toBe('error')
    expect(result.current.decisions.r1).toBeUndefined()
    expect(result.current.correctionErrors.r1).toBe('The reference list changed. Refresh and try again.')
    expect(result.current.correctionPending.r1).toBe(false)
  })

  it('leaves the next reference untouched when the judged one is removed before the answer arrives', async () => {
    const removed = { ref_uid: 'a', index: 0, title: 'Cited paper', status: 'error', errors: flagged.errors, warnings: [] }
    const next = { ref_uid: 'b', index: 1, title: 'Next paper', status: 'verified', errors: [], warnings: [] }
    useCheckStore.setState({ references: [removed, next], currentCheckId: 5 })
    useHistoryStore.setState({
      selectedCheck: { id: 5, status: 'completed', results: [removed, next] },
      history: [{ id: 5, status: 'completed', results: [removed, next] }],
    })
    let answer
    decideReferenceWarning.mockReturnValue(new Promise(resolve => { answer = resolve }))
    const { result } = renderHook(() => useCorrectionActions(5))
    let saving
    act(() => { saving = result.current.keepOriginal(removed, 0, 'uid:a', 'verified') })

    // Removing the row and reloading the check moves the next reference to index 0.
    const renumbered = { ...next, index: 0 }
    act(() => {
      useCheckStore.setState({ references: [renumbered] })
      useHistoryStore.setState({
        selectedCheck: { id: 5, status: 'completed', results: [renumbered] },
        history: [{ id: 5, status: 'completed', results: [renumbered] }],
      })
    })
    await act(async () => {
      answer({ data: { reference: { ...removed, status: 'verified', errors: [], user_verdict: { status: 'verified' } } } })
      await saving
    })

    expect(useCheckStore.getState().references).toEqual([renumbered])
    expect(useHistoryStore.getState().selectedCheck.results).toEqual([renumbered])
    expect(useHistoryStore.getState().history[0].results).toEqual([renumbered])
  })
})
