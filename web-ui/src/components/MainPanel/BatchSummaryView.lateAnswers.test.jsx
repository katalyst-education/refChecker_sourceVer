import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import BatchSummaryView from './BatchSummaryView'
import { useHistoryStore } from '../../stores/useHistoryStore'

const api = vi.hoisted(() => ({
  getTeams: vi.fn(), shareBatchWithTeam: vi.fn(), cancelBatch: vi.fn(), deleteCheck: vi.fn(),
  getBatch: vi.fn(), getHistory: vi.fn(), getCheckDetail: vi.fn(),
}))
vi.mock('../../utils/api', () => api)
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))
vi.mock('../Presence/PresenceAvatars', () => ({ default: () => null }))

const deferred = () => {
  let resolve
  const promise = new Promise(yes => { resolve = yes })
  return { promise, resolve }
}
const finished = { id: 2, status: 'completed', paper_title: 'Finished paper', total_refs: 3, batch_id: 'b1' }
const running = { id: 1, status: 'in_progress', paper_title: 'Running paper', total_refs: 2, batch_id: 'b1' }
const batchOf = (...checks) => ({ batch_id: 'b1', batch_label: 'Synthetic batch', team_id: null, checks })
// Another check from the sidebar; its results are local, so opening it needs no request.
const elsewhere = { id: 7, status: 'completed', paper_title: 'Other paper', results: [{ title: 'Reference', status: 'verified' }] }

const open = batch => {
  useHistoryStore.setState({
    history: [elsewhere], selectedBatchId: 'b1', selectedBatch: batch, selectedCheckId: null, selectedCheck: null,
    isLoadingBatch: false, batchError: null, detailCache: {},
  })
  return render(<BatchSummaryView />)
}
const leave = () => act(() => useHistoryStore.getState().selectCheck(7))
const selection = () => {
  const { selectedBatchId, selectedCheckId } = useHistoryStore.getState()
  return { selectedBatchId, selectedCheckId }
}

describe('Batch summary: answers that arrive after the reader moved on', () => {
  let confirm
  beforeEach(() => {
    vi.resetAllMocks()
    api.getTeams.mockResolvedValue({ data: { teams: [{ id: 3, name: 'Team three' }] } })
    api.getHistory.mockResolvedValue({ data: [elsewhere] })
    confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  })
  afterEach(() => confirm.mockRestore())

  const share = async () => fireEvent.change(await screen.findByRole('combobox', { name: 'Share batch with team' }), { target: { value: '3' } })

  it('keeps the check opened while sharing was still being saved', async () => {
    const saving = deferred()
    api.shareBatchWithTeam.mockReturnValue(saving.promise)
    open(batchOf(finished))
    await share()
    await leave()
    await act(async () => saving.resolve({}))

    expect(api.shareBatchWithTeam).toHaveBeenCalledWith('b1', 3)
    expect(selection()).toEqual({ selectedBatchId: null, selectedCheckId: 7 })
  })

  it('refreshes the batch after sharing while it is still shown', async () => {
    api.shareBatchWithTeam.mockResolvedValue({})
    api.getBatch.mockResolvedValue({ data: { ...batchOf(finished), team_id: 3 } })
    open(batchOf(finished))
    await share()
    await act(async () => {})

    expect(api.getBatch).toHaveBeenCalledWith('b1')
    expect(useHistoryStore.getState().selectedBatch.team_id).toBe(3)
    expect(selection()).toEqual({ selectedBatchId: 'b1', selectedCheckId: null })
  })

  it('keeps the check opened while Cancel all was still running', async () => {
    const cancelling = deferred()
    api.cancelBatch.mockReturnValue(cancelling.promise)
    open(batchOf(running, finished))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel all (1)' }))
    await leave()
    await act(async () => cancelling.resolve({}))

    expect(api.cancelBatch).toHaveBeenCalledWith('b1')
    expect(selection()).toEqual({ selectedBatchId: null, selectedCheckId: 7 })
  })

  it('keeps the check opened while Delete all was still running', async () => {
    const deleting = deferred()
    api.deleteCheck.mockReturnValue(deleting.promise)
    open(batchOf(finished))
    fireEvent.click(screen.getByRole('button', { name: 'Delete all' }))
    await leave()
    await act(async () => deleting.resolve({}))

    expect(api.deleteCheck).toHaveBeenCalledWith(2)
    expect(selection()).toEqual({ selectedBatchId: null, selectedCheckId: 7 })
  })

  it.each([
    ['the batch overview', {}],
    ['one of its deleted papers', { selectedCheckId: 2, selectedCheck: { ...finished, results: [] } }],
  ])('clears the selection after Delete all when the reader still looks at %s', async (_view, shown) => {
    const deleting = deferred()
    api.deleteCheck.mockReturnValue(deleting.promise)
    open(batchOf(finished))
    fireEvent.click(screen.getByRole('button', { name: 'Delete all' }))
    act(() => useHistoryStore.setState(shown))
    await act(async () => deleting.resolve({}))

    expect(selection()).toEqual({ selectedBatchId: null, selectedCheckId: null })
  })
})
