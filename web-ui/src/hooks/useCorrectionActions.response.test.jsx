import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import useCorrectionActions from './useCorrectionActions'
import { useCheckStore } from '../stores/useCheckStore'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useCorrectionDecisionsStore } from '../stores/useCorrectionDecisionsStore'
import { getCheckDetail, verifyReferenceInCheck } from '../utils/api'

vi.mock('../utils/api', () => ({ getCheckDetail: vi.fn(), verifyReferenceInCheck: vi.fn() }))

const deferred = () => {
  let resolve
  const promise = new Promise(yes => { resolve = yes })
  return { promise, resolve }
}
const original = { ref_uid: 'target', id: 11, index: 0, title: 'Cited paper', status: 'error', errors: [{ error_type: 'year' }] }
const corrected = { ...original, title: 'Corrected paper', status: 'verified', errors: [] }
const neighbor = { ref_uid: 'neighbor', id: 12, index: 1, title: 'Neighbor', status: 'verified' }
const saved = results => ({ id: 5, status: 'completed', total_refs: 2, processed_refs: 2, results })

beforeEach(() => {
  vi.resetAllMocks()
  useCorrectionDecisionsStore.getState().reset()
  useHistoryStore.getState().clearSelection()
  useHistoryStore.setState({ detailCache: {} })
})

it.each(['apply', 'restore'])('%s commits by UID to each list and invalidates an older GET', async action => {
  const before = action === 'apply' ? original : { ...corrected, _pre_correction: original }
  const after = action === 'apply' ? corrected : original
  useCheckStore.setState({ currentCheckId: 5, references: [neighbor, before] })
  useHistoryStore.setState({ selectedCheckId: 5, selectedCheck: saved([before, neighbor]), history: [saved([neighbor, before])] })
  const older = deferred(), write = deferred()
  getCheckDetail.mockReturnValueOnce(older.promise).mockResolvedValueOnce({ data: saved([neighbor, after]) })
  verifyReferenceInCheck.mockReturnValueOnce(write.promise)
  const { result } = renderHook(() => useCorrectionActions(5))
  let editing, loading
  act(() => {
    editing = action === 'apply' ? result.current.applyAndReverify(before, 0) : result.current.restoreOriginal(before, 0)
    loading = useHistoryStore.getState().selectCheck(5, { force: true })
    // The currently open detail can be in a different order than the Recent row.
    useHistoryStore.setState({ selectedCheck: saved([before, neighbor]) })
  })
  await act(async () => {
    write.resolve({ data: { reference: after } })
    await editing
  })

  expect(useCheckStore.getState().references).toMatchObject([neighbor, { ...after, index: 1 }])
  expect(useHistoryStore.getState().selectedCheck.results).toMatchObject([after, neighbor])
  expect(useHistoryStore.getState().history[0].results).toMatchObject([neighbor, after])
  expect(useHistoryStore.getState().history[0].results[1]._pre_correction).toEqual(action === 'apply' ? original : undefined)

  await act(async () => {
    older.resolve({ data: saved([neighbor, before]) })
    await loading
  })
  expect(getCheckDetail).toHaveBeenCalledTimes(2)
  expect(useHistoryStore.getState().detailCache[5].check.results).toMatchObject([neighbor, after])
})
