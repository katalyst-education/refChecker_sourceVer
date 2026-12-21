import { act, renderHook } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import useCancelCheck from './useCancelCheck'

const mocks = vi.hoisted(() => ({ cancel: vi.fn(), update: vi.fn(), mark: vi.fn(), refresh: vi.fn(), error: vi.fn() }))
vi.mock('../utils/api', () => ({ cancelCheck: mocks.cancel }))
vi.mock('../stores/useCheckStore', () => ({ useCheckStore: Object.assign(
  select => select({ currentCheckId: 7, sessionId: 'live' }),
  { getState: () => ({ sessionId: 'live', cancelCheck: mocks.mark, setError: mocks.error }) },
) }))
vi.mock('../stores/useHistoryStore', () => ({ useHistoryStore: Object.assign(
  select => select({ selectedCheckId: 7, selectedCheck: { session_id: 'live' } }),
  { getState: () => ({ updateHistoryProgress: mocks.update, fetchHistory: mocks.refresh }) },
) }))

beforeEach(() => vi.clearAllMocks())

it('refreshes instead of marking a check cancelled when completion already won', async () => {
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: false } })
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
