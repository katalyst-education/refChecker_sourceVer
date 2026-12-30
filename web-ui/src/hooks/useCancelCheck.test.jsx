import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import useCancelCheck from './useCancelCheck'

const mocks = vi.hoisted(() => ({ cancel: vi.fn(), update: vi.fn(), mark: vi.fn(), refresh: vi.fn(), error: vi.fn(), history: {} }))
vi.mock('../utils/api', () => ({ cancelCheck: mocks.cancel }))
vi.mock('../stores/useCheckStore', () => ({ useCheckStore: Object.assign(
  select => select({ currentCheckId: 7, sessionId: 'live' }),
  { getState: () => ({ sessionId: 'live', cancelCheck: mocks.mark, setError: mocks.error }) },
) }))
vi.mock('../stores/useHistoryStore', () => ({ useHistoryStore: Object.assign(
  select => select(mocks.history),
  { getState: () => ({ ...mocks.history, updateHistoryProgress: mocks.update, fetchHistory: mocks.refresh }) },
) }))

const selectCheck = (id, session) => { mocks.history = { selectedCheckId: id, selectedCheck: { session_id: session } } }

beforeEach(() => {
  vi.resetAllMocks()
  selectCheck(7, 'live')
})

it.each([false, undefined])('requires explicit cancellation confirmation (cancelled: %s)', async (cancelled) => {
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled } })
  const { result } = renderHook(() => useCancelCheck())
  await act(() => result.current.cancel())
  expect(mocks.refresh).toHaveBeenCalledOnce()
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()
  expect(result.current.cancelFailed).toBe(false)
})

it('reports rejection locally before refresh finishes, without touching check status', async () => {
  mocks.cancel.mockRejectedValueOnce(new Error('Connection lost'))
  let rejectRefresh
  mocks.refresh.mockImplementationOnce(() => new Promise((resolve, reject) => { rejectRefresh = reject }))
  const { result } = renderHook(() => useCancelCheck())
  let stopping
  await act(async () => { stopping = result.current.cancel() })
  expect(result.current.cancelFailed).toBe(true)
  expect(mocks.refresh).toHaveBeenCalledOnce()
  await act(async () => { rejectRefresh(new Error('Refresh failed')); await stopping })
  expect(result.current.cancelFailed).toBe(true)
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()
  expect(mocks.error).not.toHaveBeenCalled()

  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: true } })
  await act(() => result.current.cancel())
  expect(result.current.cancelFailed).toBe(false)
  expect(mocks.update).toHaveBeenCalledWith(7, { status: 'cancelled' })
  expect(mocks.mark).toHaveBeenCalledOnce()
})

it('does not present a refresh failure after a normal completion race as a stop failure', async () => {
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: false } })
  mocks.refresh.mockRejectedValueOnce(new Error('Refresh failed'))
  const { result } = renderHook(() => useCancelCheck())
  await act(() => result.current.cancel())
  expect(result.current.cancelFailed).toBe(false)
  expect(mocks.refresh).toHaveBeenCalledOnce()
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()
})

it('ignores a late failure once a newer stop has confirmed cancellation', async () => {
  let rejectFirst
  mocks.cancel.mockImplementationOnce(() => new Promise((resolve, reject) => { rejectFirst = reject }))
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: true } })
  const { result } = renderHook(() => useCancelCheck())
  let first
  act(() => { first = result.current.cancel() })
  await act(() => result.current.cancel())
  await act(async () => { rejectFirst(new Error('Lost first response')); await first })

  expect(mocks.cancel.mock.calls).toEqual([['live'], ['live']])
  expect(result.current.cancelFailed).toBe(false)
  expect(mocks.update).toHaveBeenCalledExactlyOnceWith(7, { status: 'cancelled' })
  expect(mocks.mark).toHaveBeenCalledOnce()
})

it('does not show an old check failure after switching to a different check', async () => {
  let rejectFirst
  mocks.cancel.mockImplementationOnce(() => new Promise((resolve, reject) => { rejectFirst = reject }))
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: false } })
  const { result, rerender } = renderHook(() => useCancelCheck())
  let first
  act(() => { first = result.current.cancel() })
  selectCheck(8, 'other')
  rerender()
  await act(async () => { rejectFirst(new Error('Old check connection lost')); await first })
  expect(result.current.cancelFailed).toBe(false)

  await act(() => result.current.cancel())
  expect(mocks.cancel.mock.calls).toEqual([['live'], ['other']])
  expect(result.current.cancelFailed).toBe(false)
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()
})

it('still applies an earlier confirmed stop when the newer stop found no running session', async () => {
  let resolveFirst
  mocks.cancel.mockImplementationOnce(() => new Promise(resolve => { resolveFirst = resolve }))
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: false } })
  const { result } = renderHook(() => useCancelCheck())
  let first
  act(() => { first = result.current.cancel() })
  await act(() => result.current.cancel())
  expect(mocks.refresh).toHaveBeenCalledOnce()
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()

  await act(async () => { resolveFirst({ data: { cancelled: true } }); await first })
  expect(result.current.cancelFailed).toBe(false)
  expect(mocks.update).toHaveBeenCalledExactlyOnceWith(7, { status: 'cancelled' })
  expect(mocks.mark).toHaveBeenCalledOnce()
})
