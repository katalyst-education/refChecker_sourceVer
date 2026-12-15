import { act, renderHook } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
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

it('refreshes instead of marking a check cancelled when completion already won', async () => {
  mocks.cancel.mockResolvedValueOnce({ data: { cancelled: false } })
  const { result } = renderHook(() => useCancelCheck())
  await act(() => result.current.cancel())
  expect(mocks.refresh).toHaveBeenCalledOnce()
  expect(mocks.update).not.toHaveBeenCalled()
  expect(mocks.mark).not.toHaveBeenCalled()
})
