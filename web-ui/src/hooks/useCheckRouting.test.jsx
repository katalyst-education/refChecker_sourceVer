import { StrictMode } from 'react'
import { renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useCheckRouting } from './useCheckRouting'
import { useHistoryStore } from '../stores/useHistoryStore'
import * as api from '../utils/api'

vi.mock('../utils/api', () => ({ getCheckDetail: vi.fn() }))

afterEach(() => {
  useHistoryStore.getState().clearSelection()
  window.history.replaceState(null, '', '/')
  vi.resetAllMocks()
})

it('requests a missing deep-linked check only once when an enabled routing effect mounts in StrictMode', async () => {
  api.getCheckDetail.mockRejectedValue(Object.assign(new Error('Not found'), { response: { status: 404 } }))
  window.history.replaceState(null, '', '/check/9999')
  renderHook(() => useCheckRouting(true, () => {}), { wrapper: StrictMode })
  await waitFor(() => expect(useHistoryStore.getState().detailError).toBe(true))
  expect(api.getCheckDetail).toHaveBeenCalledExactlyOnceWith(9999)
  expect(useHistoryStore.getState().detailErrorStatus).toBe(404)
})
