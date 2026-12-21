import { beforeEach, describe, expect, it, vi } from 'vitest'
import { buildReferenceSummary } from '../utils/referenceStatus'

vi.mock('../utils/api', () => ({ getCheckDetail: vi.fn() }))
vi.mock('../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const ref = (status, extra = {}) => ({ status, errors: [], warnings: [], ...extra })
const partial = () => ({ id: 27, status: 'in_progress', total_refs: 262,
  processed_refs: 28, results: [
    ...Array.from({ length: 17 }, () => ref('verified')),
    ...Array.from({ length: 245 }, () => ref('pending')),
  ] })
const complete = (status = 'completed') => ({ id: 27, status, total_refs: 262, processed_refs: 262,
  results: [
    ...Array.from({ length: 163 }, () => ref('verified')),
    ...Array.from({ length: 19 }, (_, i) => ref('error', { errors: [
      { error_type: 'title' }, ...(i < 6 ? [{ error_type: 'unverified' }] : []),
    ] })),
    ...Array.from({ length: 41 }, () => ref('warning', { warnings: [{ warning_type: 'year' }] })),
    ...Array.from({ length: 39 }, () => ref('unverified', { errors: [{ error_type: 'unverified' }] })),
  ] })

beforeEach(() => { vi.resetModules(); vi.resetAllMocks() })

async function setup() {
  const api = await import('../utils/api')
  const { useHistoryStore: store } = await import('./useHistoryStore')
  const initial = partial()
  store.setState({ history: [initial], selectedCheckId: initial.id, selectedCheck: initial, detailCache: {} })
  return { api, store }
}

describe('terminal history refresh', () => {
  it.each(['completed', 'cancelled', 'error'])('replaces missing WebSocket results after %s', async status => {
    const { api, store } = await setup()
    const response = deferred()
    api.getCheckDetail.mockReturnValueOnce(response.promise)
    const refreshing = store.getState().updateHistoryProgress(27, { status, processed_refs: 262 })
    expect(store.getState().history[0].results[100].status).toBe('pending')
    await Promise.resolve()
    expect(api.getCheckDetail).toHaveBeenCalledWith(27)
    response.resolve({ data: complete(status) })
    await refreshing
    const saved = store.getState().history[0]
    // Exclusive buckets (B34): an error that also carries an unverified marker
    // counts once, as an error, so the buckets add up to all 262 references.
    expect(buildReferenceSummary({ stats: saved, references: saved.results, isComplete: true }).references)
      .toEqual({ verified: 163, errors: 19, warnings: 41, suggestions: 0, unverified: 39 })
    expect(store.getState().selectedCheck.results).toEqual(saved.results)
    expect(store.getState().detailCache[27].check.results).toEqual(saved.results)
    expect(store.getState().selectedCheckId).toBe(27)
  })

  it('refreshes a background completion while preserving the current selection', async () => {
    const { api, store } = await setup()
    const selected = { id: 99, status: 'completed', results: [ref('verified')] }
    store.setState({ history: [partial(), selected], selectedCheckId: 99, selectedCheck: selected })
    api.getCheckDetail.mockResolvedValueOnce({ data: complete() })
    await store.getState().updateHistoryProgress(27, { status: 'completed' })
    expect(store.getState().selectedCheckId).toBe(99)
    expect(store.getState().selectedCheck).toBe(selected)
    expect(store.getState().history[0].results).toEqual(complete().results)
  })

  it('keeps a newer reference edit when an earlier terminal request finishes', async () => {
    const { api, store } = await setup()
    const response = deferred()
    api.getCheckDetail.mockReturnValueOnce(response.promise)
    const refreshing = store.getState().updateHistoryProgress(27, { status: 'completed' })
    await Promise.resolve()
    const edited = ref('warning', { title: 'Manually corrected title', warnings: [{ warning_type: 'year' }] })
    store.getState().replaceHistoryReference(27, edited, () => 0)
    response.resolve({ data: complete() })
    await refreshing
    expect(store.getState().history[0].results[0]).toBe(edited)
    expect(store.getState().selectedCheck.results[0]).toBe(edited)
    expect(store.getState().detailCache[27]).toBeUndefined()
  })

  it('hydrates a just-completed card selected while its background refresh is pending', async () => {
    const { api, store } = await setup()
    const other = { id: 99, status: 'completed', results: [ref('verified')] }
    store.setState({ selectedCheckId: 99, selectedCheck: other })
    const response = deferred()
    api.getCheckDetail.mockReturnValueOnce(response.promise)
    const refreshing = store.getState().updateHistoryProgress(27, { status: 'completed' })
    await Promise.resolve()
    await store.getState().selectCheck(27)
    expect(store.getState().selectedCheck).toBe(store.getState().history[0])
    response.resolve({ data: complete() })
    await refreshing
    expect(api.getCheckDetail).toHaveBeenCalledTimes(1)
    expect(store.getState().selectedCheckId).toBe(27)
    expect(store.getState().selectedCheck.results).toEqual(complete().results)
  })

  it('preserves a restarted active run when its earlier completion response arrives', async () => {
    const { api, store } = await setup()
    const response = deferred()
    api.getCheckDetail.mockReturnValueOnce(response.promise)
    const refreshing = store.getState().updateHistoryProgress(27, { status: 'completed' })
    await Promise.resolve()
    store.getState().updateHistoryProgress(27, { status: 'in_progress', processed_refs: 0, results: [ref('pending')] })
    response.resolve({ data: complete() })
    await refreshing
    expect(store.getState().history[0].status).toBe('in_progress')
    expect(store.getState().history[0].results).toEqual([ref('pending')])
    expect(store.getState().selectedCheck.status).toBe('in_progress')
    expect(store.getState().detailCache[27]).toBeUndefined()
  })

  it('captures terminal refresh guards after the remaining current WebSocket batch patches', async () => {
    const { api, store } = await setup()
    api.getCheckDetail.mockResolvedValueOnce({ data: complete() })
    const refreshing = store.getState().updateHistoryProgress(27, { status: 'completed' })
    store.getState().updateHistoryReference(27, 17, ref('verified'))
    await refreshing
    expect(store.getState().history[0].results[100].status).toBe('verified')
    expect(store.getState().history[0].results).toEqual(complete().results)
  })

  it('keeps the terminal state after a refresh failure', async () => {
    const { api, store } = await setup()
    api.getCheckDetail.mockRejectedValueOnce(new Error('Temporary connection failure'))
    await store.getState().updateHistoryProgress(27, { status: 'error' })
    expect(store.getState().history[0].status).toBe('error')
    expect(store.getState().selectedCheckId).toBe(27)
    expect(store.getState().error).toBeNull()
  })

  it('refreshes once for the transition and preserves a newer selection made during the request', async () => {
    const { api, store } = await setup()
    const response = deferred()
    api.getCheckDetail.mockReturnValueOnce(response.promise)
    const refreshing = store.getState().updateHistoryProgress(27, { status: 'completed' })
    await Promise.resolve()
    const other = { id: 99, status: 'completed', results: [ref('verified')] }
    store.setState({ selectedCheckId: 99, selectedCheck: other })
    response.resolve({ data: complete() })
    await refreshing
    store.getState().updateHistoryProgress(27, { status: 'completed' })
    expect(api.getCheckDetail).toHaveBeenCalledTimes(1)
    expect(store.getState().selectedCheckId).toBe(99)
    expect(store.getState().selectedCheck).toBe(other)
    expect(store.getState().history[0].results).toEqual(complete().results)
  })
})
