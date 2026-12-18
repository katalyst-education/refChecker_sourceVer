import { StrictMode } from 'react'
import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useCheckRouting } from './useCheckRouting'
import { useHistoryStore } from '../stores/useHistoryStore'
import { useSettingsStore } from '../stores/useSettingsStore'
import * as api from '../utils/api'

vi.mock('../utils/api', () => ({ getCheckDetail: vi.fn(), getBatch: vi.fn() }))

afterEach(() => {
  useSettingsStore.setState({ isSettingsOpen: false, initialSection: null })
  useHistoryStore.getState().clearSelection()
  window.history.replaceState(null, '', '/')
  vi.resetAllMocks()
})

it('requests a missing deep-linked check only once when an enabled routing effect mounts in StrictMode', async () => {
  api.getCheckDetail.mockRejectedValue(Object.assign(new Error('Not found'), { response: { status: 404 } }))
  window.history.replaceState(null, '', '/check/9999')
  renderHook(() => useCheckRouting(true), { wrapper: StrictMode })
  await waitFor(() => expect(useHistoryStore.getState().detailError).toBe(true))
  expect(api.getCheckDetail).toHaveBeenCalledExactlyOnceWith(9999)
  expect(useHistoryStore.getState().detailErrorStatus).toBe(404)
})

it('loads a batch directly from its path without any browser-history state', async () => {
  api.getBatch.mockResolvedValue({ data: { batch_id: 'synthetic-batch', checks: [] } })
  window.history.replaceState(null, '', '/batch/synthetic-batch')
  renderHook(() => useCheckRouting(true))
  await waitFor(() => expect(api.getBatch).toHaveBeenCalledExactlyOnceWith('synthetic-batch'))
  expect(useHistoryStore.getState().selectedBatchId).toBe('synthetic-batch')
})

it.each([null, 'stale-hint'])('reconstructs the parent of a direct batch child from its detail (hint: %s)', async (hint) => {
  const batchId = 'synthetic-batch'
  api.getBatch.mockResolvedValue({ data: { batch_id: batchId, checks: [] } })
  api.getCheckDetail.mockResolvedValue({ data: { id: 41, batch_id: batchId, status: 'completed' } })
  window.history.replaceState(hint ? { refcheckerBatchId: hint } : null, '', '/check/41')
  renderHook(() => useCheckRouting(true))
  await waitFor(() => expect(useHistoryStore.getState().selectedCheck?.id).toBe(41))
  expect(useHistoryStore.getState().selectedBatchId).toBe(batchId)
  expect(window.location.pathname).toBe('/check/41')
  await act(() => useHistoryStore.getState().backToBatch())
  expect(window.location.pathname).toBe('/batch/synthetic-batch')
  expect(api.getBatch).toHaveBeenCalledExactlyOnceWith(batchId)
})

it('gives a selected batch a URL and preserves confirmed batch context on the child entry', async () => {
  const batchId = 'synthetic-batch'
  api.getBatch.mockResolvedValue({ data: { batch_id: batchId, checks: [] } })
  api.getCheckDetail.mockResolvedValue({ data: { id: 41, batch_id: batchId, status: 'completed' } })
  const { result } = renderHook(() => useCheckRouting(true))
  await act(() => useHistoryStore.getState().selectBatch(batchId))
  expect(result.current.entry.pathname).toBe('/batch/synthetic-batch')
  await act(() => useHistoryStore.getState().openBatchChild(41))
  expect(result.current.entry).toMatchObject({ pathname: '/check/41', batchId })
  window.history.back()
  await waitFor(() => expect(useHistoryStore.getState().selectedCheckId).toBeNull())
  expect(window.location.pathname).toBe('/batch/synthetic-batch')
  window.history.forward()
  await waitFor(() => expect(useHistoryStore.getState().selectedCheck).toMatchObject({ id: 41, batch_id: batchId }))
  expect(window.location.pathname).toBe('/check/41')
  expect(useHistoryStore.getState().selectedBatchId).toBe(batchId)
})

it.each([
  ['a new check', (store) => store.selectCheck(-1)],
  ['a cleared selection', (store) => store.clearSelection()],
])('restores the URL check after Settings closes over %s made in the background', async (_, clear) => {
  api.getCheckDetail.mockResolvedValue({ data: { id: 5, status: 'completed' } })
  window.history.replaceState(null, '', '/check/5')
  renderHook(() => useCheckRouting(true))
  await waitFor(() => expect(useHistoryStore.getState().selectedCheck).toMatchObject({ id: 5 }))
  act(() => { useSettingsStore.getState().openSettings() })
  expect(window.location.pathname).toBe('/settings')
  await act(() => clear(useHistoryStore.getState()))
  expect(window.location.pathname).toBe('/settings')
  act(() => { useSettingsStore.getState().closeSettings() })
  await waitFor(() => expect(window.location.pathname).toBe('/check/5'))
  // The page shown below Settings follows its URL, not the stale background selection.
  await waitFor(() => expect(useHistoryStore.getState().selectedCheckId).toBe(5))
  expect(api.getCheckDetail).toHaveBeenCalledTimes(2)
})
