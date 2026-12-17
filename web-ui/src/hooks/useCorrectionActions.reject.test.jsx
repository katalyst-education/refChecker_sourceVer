import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import useCorrectionActions from './useCorrectionActions'
import { useCheckStore } from '../stores/useCheckStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useCorrectionDecisionsStore } from '../stores/useCorrectionDecisionsStore'
import { decideReferenceWarning } from '../utils/api'

vi.mock('../utils/api', () => ({ decideReferenceWarning: vi.fn(), verifyReferenceInCheck: vi.fn() }))

const withUid = (uid, row) => (uid ? { ref_uid: uid, ...row } : row)
const candidate = uid => withUid(uid, {
  index: 0, title: 'Cited paper', status: 'warning', errors: [],
  warnings: [{ error_type: 'possible_alternative', requires_user_confirmation: true }],
})
const dismissed = reference => ({ ...reference, status: 'unverified', warnings: [], match_decision: 'kept_cited' })

// Check 5 is open; check 9 is the live check and numbers its references alike.
describe('useCorrectionActions rejectCorrection', () => {
  beforeEach(() => {
    decideReferenceWarning.mockReset()
    useCorrectionDecisionsStore.getState().reset()
  })

  it.each([
    ['other reference ids', 'a1', 'b1'],
    ['no reference ids yet', null, null],
  ])('leaves the live check alone when it is a different check (%s)', async (_case, openUid, liveUid) => {
    const opened = candidate(openUid)
    const live = withUid(liveUid, { index: 0, title: 'Live paper', status: 'verified', errors: [], warnings: [] })
    useCheckStore.setState({ references: [live], currentCheckId: 9 })
    useHistoryStore.setState({
      selectedCheckId: 5, selectedCheck: { id: 5, status: 'completed', results: [opened] },
      history: [{ id: 5, status: 'completed', results: [opened] }],
    })
    decideReferenceWarning.mockResolvedValue({ data: { reference: dismissed(opened) } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.rejectCorrection(opened, 0, 'row'))

    expect(decideReferenceWarning).toHaveBeenCalledWith(5, expect.any(String), expect.objectContaining({ decision: 'dismissed' }))
    expect(useCheckStore.getState().references).toEqual([live])
    expect(useHistoryStore.getState().selectedCheck.results[0].match_decision).toBe('kept_cited')
    expect(useHistoryStore.getState().history[0].results[0].match_decision).toBe('kept_cited')
  })

  it('does not place the answer by the rows of a check opened in the meantime', async () => {
    const opened = candidate(null)
    const first = { index: 0, title: 'First paper', status: 'verified', errors: [], warnings: [] }
    const other = { id: 9, status: 'completed', results: [{ index: 0, title: 'Other paper', status: 'verified' }] }
    const own = { id: 5, status: 'completed', results: [first, { ...opened, index: 1 }] }
    useCheckStore.setState({ references: [], currentCheckId: null })
    useHistoryStore.setState({ selectedCheckId: 5, selectedCheck: own, history: [own, other] })
    let answer
    decideReferenceWarning.mockReturnValue(new Promise(resolve => { answer = resolve }))
    const { result } = renderHook(() => useCorrectionActions(5))
    let rejecting
    act(() => { rejecting = result.current.rejectCorrection(opened, 0, 'row') })
    act(() => useHistoryStore.setState({ selectedCheckId: 9, selectedCheck: other }))
    await act(async () => {
      answer({ data: { reference: dismissed(opened) } })
      await rejecting
    })

    expect(useHistoryStore.getState().selectedCheck).toEqual(other)
    expect(useHistoryStore.getState().history[0].results[0]).toEqual(first)
  })

  it('still updates the live rows of the same check', async () => {
    const opened = candidate('a1')
    useCheckStore.setState({ references: [opened], currentCheckId: 5 })
    useHistoryStore.setState({ selectedCheckId: 5, selectedCheck: { id: 5, status: 'completed', results: [opened] }, history: [] })
    decideReferenceWarning.mockResolvedValue({ data: { reference: dismissed(opened) } })
    const { result } = renderHook(() => useCorrectionActions(5))
    await act(() => result.current.rejectCorrection(opened, 0, 'row'))

    expect(useCheckStore.getState().references[0].match_decision).toBe('kept_cited')
  })
})
