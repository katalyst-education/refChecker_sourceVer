import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../utils/api', () => ({
  getBatch: vi.fn(), getCheckDetail: vi.fn(), getHistory: vi.fn(), deleteCheck: vi.fn(), updateCheckLabel: vi.fn(),
}))
const deferred = () => {
  let resolve, reject
  const promise = new Promise((yes, no) => { resolve = yes; reject = no })
  return { promise, resolve, reject }
}
const check = (id, extra = {}) => ({ id, status: 'completed', results: [{ title: `Paper ${id}`, status: 'verified' }], ...extra })

beforeEach(() => { vi.resetModules(); vi.resetAllMocks() })
afterEach(() => { vi.clearAllTimers(); vi.useRealTimers() })

describe('continuing a cancelled check', () => {
  const recent = { id: 42, status: 'cancelled', total_refs: 3, processed_refs: 1,
    results: [{ index: 1, ref_uid: 'a', status: 'verified' }] }
  const unchecked = [{ index: 2, ref_uid: 'b', status: 'pending' }, { index: 3, ref_uid: 'c', status: 'pending' }]
  const detail = { ...recent, unchecked_references: unchecked }

  it('hydrates unchecked rows when opened from Recent checks', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    api.getCheckDetail.mockResolvedValueOnce({ data: detail })
    store.setState({ history: [recent] })
    await store.getState().selectCheck(recent.id)
    expect(api.getCheckDetail).toHaveBeenCalledWith(recent.id)
    expect(store.getState().selectedCheck.unchecked_references).toEqual(unchecked)
  })

  it('advances processed_refs on the first live result without waiting for detail', async () => {
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const { useReferenceSearchStore: searches } = await import('./useReferenceSearchStore')
    store.setState({ selectedCheckId: recent.id, selectedCheck: detail, history: [detail] })
    const operation = { operation_id: 'resume', check_id: recent.id, reference_key: 'check:reextract-errors', status: 'running' }
    searches.getState().register(operation)
    searches.getState().handleMessage({ ...operation, type: 'reference_reextract_progress', sequence: 1,
      updated_reference_key: 'uid:b', reference: { ...unchecked[0], status: 'verified' } })
    const state = store.getState()
    expect(state.selectedCheck.results.map(ref => ref.ref_uid)).toEqual(['a', 'b'])
    expect(state.selectedCheck.unchecked_references).toEqual([unchecked[1]])
    expect(state.selectedCheck.processed_refs).toBe(2)
    expect(state.history[0].processed_refs).toBe(2)
  })
})

describe('URL-driven selection', () => {
  it('does not replace a deep link when initial history finishes later', async () => {
    vi.useFakeTimers()
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const history = deferred()
    api.getHistory.mockReturnValueOnce(history.promise)
    api.getCheckDetail.mockResolvedValueOnce({ data: check(52) })
    const initializing = store.getState().initializeWithPlaceholder()
    await store.getState().selectCheck(52, { verifyAccess: true })
    history.resolve({ data: [check(41)] })
    await initializing
    expect(store.getState().selectedCheckId).toBe(52)
    expect(store.getState().selectedCheck).toEqual(check(52))
  })

  it.each([null, 'unrelated', 'own'])('restores the batch the server confirms, whatever the URL hint (%s)', async batchId => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const child = check(52, { batch_id: 'own' })
    store.setState({ selectedBatchId: 'stale', selectedBatch: { batch_id: 'stale' } })
    api.getCheckDetail.mockResolvedValueOnce({ data: child })
    const opening = store.getState().selectCheck(52, { verifyAccess: true, batchId })
    expect(store.getState().selectedBatchId).toBeNull()
    await opening
    expect(store.getState().selectedBatchId).toBe('own')
    expect(store.getState().selectedBatch).toBeNull()
  })

  it('does not display cached details while revalidating a route that now denies access', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const cached = check(52)
    store.setState({ history: [cached], selectedCheckId: 41, selectedCheck: check(41),
      detailCache: { 52: { check: cached, fetchedAt: Date.now() } } })
    const detail = deferred()
    api.getCheckDetail.mockReturnValueOnce(detail.promise)
    const opening = store.getState().selectCheck(52, { verifyAccess: true })
    expect(store.getState().selectedCheck).toBeNull()
    expect(store.getState().isLoadingDetail).toBe(true)
    expect(api.getCheckDetail).toHaveBeenCalledWith(52)
    detail.reject({ response: { status: 403 }, message: 'Forbidden' })
    await opening
    expect(store.getState().selectedCheck).toBeNull()
    expect(store.getState().detailError).toBe(true)
  })
})

describe('batch data requests', () => {
  const batch = label => ({ batch_id: 'b1', batch_label: label, checks: [] })
  const shown = async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.setState({ selectedBatchId: 'b1', selectedBatch: batch('Shown') })
    const first = deferred(), second = deferred()
    api.getBatch.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    return { api, store, first, second }
  }

  // Share and Cancel refresh the batch when they are done, also during a reload.
  it.each(['load first', 'refresh first'])('shows the refresh sent after a running load (%s)', async order => {
    const { api, store, first: load, second: refresh } = await shown()
    const loading = store.getState().selectBatch('b1')
    const refreshing = store.getState().refreshBatch('b1')
    expect(api.getBatch).toHaveBeenCalledTimes(2)
    const answers = [[load, loading, 'Before the action'], [refresh, refreshing, 'After the action']]
    for (const [request, done, label] of order === 'load first' ? answers : answers.reverse()) {
      request.resolve({ data: batch(label) })
      await done
    }
    expect(store.getState()).toMatchObject({ selectedBatch: { batch_label: 'After the action' }, isLoadingBatch: false, batchError: null })
  })

  it('shows an older refresh when the newest one fails', async () => {
    const { store, first, second } = await shown()
    const older = store.getState().refreshBatch('b1')
    const newest = store.getState().refreshBatch('b1')
    second.reject(new Error('Network Error'))
    await newest
    first.resolve({ data: batch('Newer than shown') })
    await older
    expect(store.getState().selectedBatch.batch_label).toBe('Newer than shown')
  })
})

describe('batch navigation', () => {
  it('deletes a selected child outside Recent without selecting an unrelated row', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const child = check(52, { batch_id: 'batch' })
    store.setState({ history: [check(7)], selectedCheckId: 52, selectedCheck: child,
      selectedBatchId: 'batch', selectedBatch: { batch_id: 'batch', checks: [child] } })
    api.deleteCheck.mockResolvedValueOnce({})
    await expect(store.getState().deleteCheck(52)).resolves.toBeUndefined()
    expect(store.getState()).toMatchObject({ selectedCheckId: null, selectedCheck: null, selectedBatchId: 'batch',
      selectedBatch: { checks: [] }, history: [check(7)] })
    expect(api.getCheckDetail).not.toHaveBeenCalled()
  })

  it('forgets the checks a batch action deleted and keeps the ones it could not delete', async () => {
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const gone = check(52, { batch_id: 'batch' }), left = check(53, { batch_id: 'batch' })
    const cached = item => ({ check: item, fetchedAt: Date.now() })
    store.setState({ history: [check(7), gone, left], selectedCheckId: 52, selectedCheck: gone, selectedBatchId: 'batch',
      selectedBatch: { batch_id: 'batch', checks: [gone, left] }, detailCache: { 52: cached(gone), 53: cached(left) } })
    store.getState().discardChecks([52])
    expect(store.getState()).toMatchObject({ history: [check(7), left], selectedCheckId: null, selectedCheck: null,
      selectedBatchId: 'batch', selectedBatch: { checks: [left] } })
    expect(Object.keys(store.getState().detailCache)).toEqual(['53'])

    store.setState({ selectedCheckId: 53, selectedCheck: left })
    store.getState().discardChecks([7])
    expect(store.getState()).toMatchObject({ history: [left], selectedCheckId: 53, selectedCheck: left, selectedBatchId: 'batch' })
  })

  it.each(['cached', 'local', 'fetched', 'outside recent history'])('clears the batch atomically when opening an independent check (%s)', async source => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const child = check(41, { batch_id: 'batch' })
    const independent = check(52)
    store.setState({ selectedCheckId: 41, selectedCheck: child, selectedBatchId: 'batch',
      selectedBatch: { batch_id: 'batch' }, history: source === 'outside recent history' ? [child] : [child, independent],
      detailCache: source === 'cached' ? { 52: { check: independent, fetchedAt: Date.now() } } : {},
    })
    api.getCheckDetail.mockResolvedValueOnce({ data: independent })
    const selections = []
    const unsubscribe = store.subscribe((state, previous) => {
      if (state.selectedCheckId !== previous.selectedCheckId || state.selectedBatchId !== previous.selectedBatchId) {
        selections.push([state.selectedCheckId, state.selectedBatchId])
      }
    })
    try {
      await store.getState().selectCheck(52, { force: source === 'fetched' || source === 'outside recent history' })
      expect(selections).toEqual([[52, null]])
      expect(store.getState().selectedBatch).toBeNull()
    } finally {
      unsubscribe()
    }
  })

  it('restores batch context for an older child only after its detail confirms membership', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const child = check(41, { batch_id: 'batch' })
    const olderChild = check(52, { batch_id: 'batch' })
    store.setState({ selectedCheckId: 41, selectedCheck: child, selectedBatchId: 'batch', history: [child] })
    const detail = deferred()
    api.getCheckDetail.mockReturnValueOnce(detail.promise)
    const opening = store.getState().selectCheck(52, { force: true })
    expect(store.getState().selectedCheckId).toBe(52)
    expect(store.getState().selectedBatchId).toBeNull()
    detail.resolve({ data: olderChild })
    await opening
    expect(store.getState().selectedBatchId).toBe('batch')
  })

  it.each([false, true])('retains the hint when the same pending Library check is opened again (history hydrated: %s)', async hydrated => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const pending = deferred()
    const olderChild = check(52, { batch_id: 'batch' })
    store.setState({ selectedCheckId: 41, selectedBatchId: 'batch' })
    api.getCheckDetail.mockReturnValueOnce(pending.promise).mockResolvedValueOnce({ data: olderChild })
    const first = store.getState().selectCheck(52, { force: true })
    if (hydrated) store.setState({ history: [{ ...olderChild, status: 'in_progress' }] })
    await store.getState().selectCheck(52, { force: true })
    expect(store.getState().selectedBatchId).toBe('batch')
    pending.resolve({ data: olderChild })
    await first
  })

  it.each([503, 403])('keeps only an unconfirmed hint after a transient error (%s)', async status => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    api.getCheckDetail.mockRejectedValueOnce({ response: { status }, message: 'Fixture detail error' })
    await store.getState().selectCheck(52, { verifyAccess: true, batchId: 'batch' })
    expect(store.getState().selectedBatchId).toBeNull()
    expect(store.getState().detailBatchCandidate).toEqual(status === 503 ? { checkId: 52, batchId: 'batch' } : null)
  })

  it.each(['success', 'failure'])('hides the previous batch and keeps loading after an outdated %s', async (outcome) => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.setState({ selectedBatchId: 'old', selectedBatch: { batch_id: 'old' } })
    const first = deferred(), second = deferred()
    api.getBatch.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise)
    const one = store.getState().selectBatch('one')
    const two = store.getState().selectBatch('two')
    expect(store.getState().selectedBatch).toBeNull()
    if (outcome === 'success') first.resolve({ data: { batch_id: 'one' } })
    else first.reject(new Error('Earlier batch failed'))
    await one
    expect(store.getState().isLoadingBatch).toBe(true)
    expect(store.getState().batchError).toBeNull()
    second.resolve({ data: { batch_id: 'two' } })
    await two
    expect(store.getState().selectedBatch.batch_id).toBe('two')
    expect(store.getState().isLoadingBatch).toBe(false)
  })

  it('clears batch context when starting a new check', async () => {
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.setState({ selectedBatchId: 'old', selectedBatch: { batch_id: 'old' } })
    await store.getState().selectCheck(-1)
    expect(store.getState().selectedBatchId).toBeNull()
    expect(store.getState().selectedBatch).toBeNull()
    expect(store.getState().selectedCheckId).toBe(-1)
  })

  it('keeps the newest response when reloading the same batch', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const older = deferred()
    api.getBatch.mockReturnValueOnce(older.promise).mockResolvedValueOnce({ data: { batch_id: 'one', batch_label: 'New label' } })
    const first = store.getState().selectBatch('one')
    await store.getState().selectBatch('one')
    older.resolve({ data: { batch_id: 'one', batch_label: 'Old label' } })
    await first
    expect(store.getState().selectedBatch.batch_label).toBe('New label')
  })

  it('clears the batch timeout after a successful load', async () => {
    vi.useFakeTimers()
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    api.getBatch.mockResolvedValueOnce({ data: { batch_id: 'one' } })
    await store.getState().selectBatch('one')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('shows loading and a recoverable error for a batch paper that fails to open', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.setState({ selectedBatchId: 'batch', selectedCheck: check(1), selectedCheckId: 1 })
    const request = deferred()
    api.getCheckDetail.mockReturnValueOnce(request.promise)
    const opening = store.getState().openBatchChild(2)
    expect(store.getState().isLoadingDetail).toBe(true)
    request.reject(new Error('Could not open paper'))
    await opening
    expect(store.getState().error).toBe('Could not open paper')
    expect(store.getState().isLoadingDetail).toBe(false)
    expect(store.getState().selectedBatchId).toBe('batch')
  })
})

describe('history mutations', () => {
  it('keeps the rechecked citation report on the same check in the detail cache', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const paper = check(1, { citation_order: { ordering: { consistent: false } } })
    const other = check(2)
    store.setState({ history: [paper, other], selectedCheck: paper, selectedCheckId: 1,
      detailCache: { 1: { check: paper, fetchedAt: Date.now() } } })
    const updated = { ordering: { consistent: true } }

    store.getState().updateCheckCitationOrder(1, updated)
    expect(store.getState().selectedCheck).toEqual({ ...paper, citation_order: updated })
    expect(store.getState().history[1]).toBe(other)
    store.getState().clearSelection()
    await store.getState().selectCheck(1)
    expect(store.getState().selectedCheck.citation_order).toBe(updated)
    expect(api.getCheckDetail).not.toHaveBeenCalled()
  })

  it.each(['label', 'title'])('keeps the updated %s when returning through the detail cache', async (field) => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const paper = check(1, { custom_label: 'Old', paper_title: 'Old' })
    store.setState({ history: [paper], selectedCheck: paper, selectedCheckId: 1,
      detailCache: { 1: { check: paper, fetchedAt: Date.now() } } })
    api.updateCheckLabel.mockResolvedValueOnce({ data: {} })
    if (field === 'label') await store.getState().updateLabel(1, 'New')
    else store.getState().updateHistoryItemTitle(1, 'New')
    store.getState().clearSelection()
    await store.getState().selectCheck(1)
    expect(store.getState().selectedCheck[field === 'label' ? 'custom_label' : 'paper_title']).toBe('New')
  })

  it('deleting a background paper leaves the current paper alone and removes cached deleted data', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const first = check(1), second = check(2)
    store.setState({ history: [first, second], selectedCheckId: 2, selectedCheck: second,
      detailCache: { 1: { check: first, fetchedAt: Date.now() } } })
    api.deleteCheck.mockResolvedValueOnce({})
    await store.getState().deleteCheck(1)
    expect(api.getCheckDetail).not.toHaveBeenCalled()
    expect(store.getState().selectedCheck).toBe(second)
    expect(store.getState().detailCache[1]).toBeUndefined()
  })

  it('keeps the latest selection while loading the paper selected after deletion', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.setState({ history: [check(1), check(2), check(3)], selectedCheckId: 1, selectedCheck: check(1) })
    api.deleteCheck.mockResolvedValueOnce({})
    const loading = deferred()
    api.getCheckDetail.mockReturnValueOnce(loading.promise)
    const deleting = store.getState().deleteCheck(1)
    await vi.waitFor(() => expect(store.getState().selectedCheckId).toBe(2))
    await store.getState().selectCheck(3)
    loading.resolve({ data: check(2) })
    await deleting
    expect(store.getState().selectedCheckId).toBe(3)
    expect(store.getState().selectedCheck.id).toBe(3)
  })

  it('deduplicates repeated history insertion for the same check', async () => {
    const { useHistoryStore: store } = await import('./useHistoryStore')
    store.getState().addToHistory(check(1))
    store.getState().addToHistory(check(1, { paper_title: 'Updated' }))
    expect(store.getState().history).toHaveLength(1)
    expect(store.getState().history[0].paper_title).toBe('Updated')
  })
})

describe('confirmed verdict during a detail request', () => {
  const flagged = { ref_uid: 'r1', title: 'Cited paper', status: 'error', errors: [{ error_type: 'year' }] }
  const kept = { ...flagged, status: 'verified', errors: [], user_verdict: { status: 'verified' } }

  const withVerdict = (row, extra = {}) => check(5, {
    total_refs: 1, processed_refs: 1, results: [row], errors_count: row.errors.length,
    refs_with_errors: row.errors.length, refs_verified: Number(!row.errors.length), ...extra,
  })

  it.each([
    ['Keep original', flagged, kept, 'its older rows'], ['Undo', kept, flagged, 'its older rows'],
    ['Keep original', flagged, kept, 'counts only'], ['Undo', kept, flagged, 'counts only'],
  ])(
    'keeps %s and matching counts through a stale history list (%s) and reopening', async (_action, before, after, shape) => {
      const api = await import('../utils/api')
      const { useHistoryStore: store } = await import('./useHistoryStore')
      const saved = withVerdict(before)
      store.setState({ history: [saved, check(6)], selectedCheckId: 5, selectedCheck: saved })
      const older = deferred()
      api.getHistory.mockReturnValueOnce(older.promise)
      const loading = store.getState().fetchHistory()
      store.getState().replaceHistoryReference(5, after, () => 0)
      // /history sends each row with its results; a row without them must not
      // drop the newer rows either.
      const { results, ...counts } = saved
      const listEntry = shape === 'counts only' ? counts : { ...counts, results }
      older.resolve({ data: [{ ...listEntry, custom_label: 'New label' }, check(6)] })
      await loading

      const expected = withVerdict(after)
      expect(store.getState().history[0]).toMatchObject({ ...expected, custom_label: 'New label' })
      await store.getState().selectCheck(6)
      await store.getState().selectCheck(5)
      expect(store.getState().selectedCheck).toMatchObject(expected)
      expect(api.getCheckDetail).not.toHaveBeenCalled()
    },
  )

  it.each([['Keep original', flagged, kept], ['Undo', kept, flagged]])(
    'keeps %s when the history list of the app start answers afterwards', async (_action, before, after) => {
      vi.useFakeTimers()
      const api = await import('../utils/api')
      const { useHistoryStore: store } = await import('./useHistoryStore')
      const saved = withVerdict(before)
      const list = deferred()
      api.getHistory.mockReturnValueOnce(list.promise)
      api.getCheckDetail.mockResolvedValueOnce({ data: saved })
      const starting = store.getState().initializeWithPlaceholder()
      await store.getState().selectCheck(5, { verifyAccess: true })
      store.getState().replaceHistoryReference(5, after, () => 0)
      list.resolve({ data: [saved, check(6)] })
      await starting

      const expected = withVerdict(after)
      expect(store.getState().history.map(item => item.id)).toEqual([-1, 5, 6])
      expect(store.getState().history[1]).toMatchObject(expected)
      await store.getState().selectCheck(6)
      await store.getState().selectCheck(5)
      expect(store.getState().selectedCheck).toMatchObject(expected)
      expect(api.getCheckDetail).toHaveBeenCalledTimes(1)
    },
  )

  it.each([['Keep original', flagged, kept], ['Undo', kept, flagged]])(
    'does not commit a stale selected-detail refresh over %s', async (_action, before, after) => {
      const api = await import('../utils/api')
      const { useHistoryStore: store } = await import('./useHistoryStore')
      const saved = withVerdict(before, { status: 'in_progress' })
      store.setState({ history: [saved], selectedCheckId: 5, selectedCheck: saved })
      api.getHistory.mockResolvedValueOnce({ data: [withVerdict(before)] })
      const older = deferred()
      api.getCheckDetail.mockReturnValueOnce(older.promise).mockResolvedValueOnce({ data: withVerdict(after) })
      const loading = store.getState().fetchHistory()
      await Promise.resolve()
      expect(api.getCheckDetail).toHaveBeenCalledWith(5)
      store.getState().replaceHistoryReference(5, after, () => 0)
      older.resolve({ data: withVerdict(before) })
      await loading

      expect(store.getState().selectedCheck).toMatchObject(withVerdict(after))
      expect(store.getState().history[0]).toMatchObject(withVerdict(after))
    },
  )

  it.each([
    ['Keep original', flagged, kept],
    ['Undo', kept, flagged],
  ])('shows the result of %s when an older detail response arrives afterwards', async (_action, before, after) => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const saved = check(5, { results: [before] })
    store.setState({ history: [saved], selectedCheckId: 5, selectedCheck: saved })
    const older = deferred()
    api.getCheckDetail.mockReturnValueOnce(older.promise).mockResolvedValueOnce({ data: check(5, { results: [after] }) })
    const loading = store.getState().selectCheck(5, { force: true })

    store.getState().replaceHistoryReference(5, after, () => 0)
    older.resolve({ data: check(5, { results: [before] }) })
    await loading

    expect(store.getState().selectedCheck.results).toEqual([after])
    expect(store.getState().history[0].results).toEqual([after])
    expect(store.getState().detailCache[5].check.results).toEqual([after])
    expect(api.getCheckDetail).toHaveBeenCalledTimes(2)
  })

  it('applies a detail response that was requested after the verdict', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const saved = check(5, { results: [flagged] })
    store.setState({ history: [saved], selectedCheckId: 5, selectedCheck: saved })
    store.getState().replaceHistoryReference(5, kept, () => 0)
    api.getCheckDetail.mockResolvedValueOnce({ data: check(5, { results: [kept], paper_title: 'Fresh' }) })

    await store.getState().selectCheck(5, { force: true })

    expect(store.getState().selectedCheck.paper_title).toBe('Fresh')
    expect(api.getCheckDetail).toHaveBeenCalledTimes(1)
  })

  it('does not reload a check the user has left in the meantime', async () => {
    const api = await import('../utils/api')
    const { useHistoryStore: store } = await import('./useHistoryStore')
    const saved = check(5, { results: [flagged] })
    store.setState({ history: [saved, check(6)], selectedCheckId: 5, selectedCheck: saved })
    const older = deferred()
    api.getCheckDetail.mockReturnValueOnce(older.promise)
    const loading = store.getState().selectCheck(5, { force: true })
    store.getState().replaceHistoryReference(5, kept, () => 0)
    await store.getState().selectCheck(6)
    older.resolve({ data: check(5, { results: [flagged] }) })
    await loading

    expect(store.getState().selectedCheckId).toBe(6)
    expect(api.getCheckDetail).toHaveBeenCalledTimes(1)
  })
})

describe('terminal live hydration from history', () => {
  it.each([22, 21])('does not replace a newly started session (check id %s)', async nextId => {
    const api = await import('../utils/api')
    const { useHistoryStore: history } = await import('./useHistoryStore')
    const { useCheckStore: live } = await import('./useCheckStore')
    const detail = deferred()
    const older = check(21, { session_id: 'session-A', paper_title: 'Paper A' })
    live.setState({ currentCheckId: 21, sessionId: 'session-A', status: 'checking', paperTitle: 'Paper A' })
    api.getHistory.mockResolvedValueOnce({ data: [older] })
    api.getCheckDetail.mockReturnValueOnce(detail.promise)
    const refreshing = history.getState().fetchHistory()
    await Promise.resolve()
    expect(api.getCheckDetail).toHaveBeenCalledWith(21)

    const current = [{ ref_uid: 'b', status: 'pending' }]
    live.setState({ currentCheckId: nextId, sessionId: 'session-B', status: 'checking', paperTitle: 'Paper B', references: current })
    detail.resolve({ data: older })
    await refreshing

    expect(live.getState()).toMatchObject({ currentCheckId: nextId, sessionId: 'session-B', status: 'checking',
      paperTitle: 'Paper B', references: current })
  })
})
