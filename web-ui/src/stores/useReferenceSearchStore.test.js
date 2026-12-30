import { beforeEach, describe, expect, it } from 'vitest'
import { useCheckStore } from './useCheckStore'
import { useHistoryStore } from './useHistoryStore'
import { useReferenceSearchStore } from './useReferenceSearchStore'

describe('reference search operation state', () => {
  it('restores the persisted sequence and rejects older replayed progress', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'reload-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'running',
      progress: { sequence: 20, completed: 8, total: 10 } })
    store.handleMessage({ type: 'reference_reextract_progress', operation_id: 'reload-job', check_id: 17,
      reference_key: 'check:reextract-errors', status: 'running', sequence: 10, completed: 2 })
    store.applySnapshot({ operation_id: 'reload-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'running',
      progress: { sequence: 15, completed: 5, total: 10 } })
    expect(store.getForReference(17, 'check:reextract-errors').progress.completed).toBe(8)
    expect(store.getForReference(17, 'check:reextract-errors').sequence).toBe(20)
  })

  it('keeps a completed run terminal when a delayed running snapshot arrives', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'done-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'completed', progress: { sequence: 30 } })
    store.applySnapshot({ operation_id: 'done-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'running', progress: { sequence: 31 } })
    expect(store.getForReference(17, 'check:reextract-errors').status).toBe('completed')
  })

  it('ignores late updates from a previous run of the same action', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'new-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'running', progress: { sequence: 1 } })
    store.handleMessage({ type: 'reference_reextract_completed', operation_id: 'old-job', check_id: 17,
      reference_key: 'check:reextract-errors', status: 'completed', sequence: 99 })
    store.applySnapshot({ operation_id: 'old-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'completed', progress: { sequence: 100 } })
    expect(store.getForReference(17, 'check:reextract-errors').operation_id).toBe('new-job')
  })

  it('retains cancellation while the server finishes the current extraction step', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'cancel-job', check_id: 17, reference_key: 'check:reextract-errors', status: 'cancelling', progress: { sequence: 1 } })
    store.handleMessage({ type: 'reference_reextract_progress', operation_id: 'cancel-job', check_id: 17,
      reference_key: 'check:reextract-errors', status: 'running', sequence: 2, completed: 3 })
    expect(store.getForReference(17, 'check:reextract-errors').status).toBe('cancelling')
    expect(store.getForReference(17, 'check:reextract-errors').progress.completed).toBe(3)
  })
  it('patches each completed row from a central re-extraction operation', () => {
    useReferenceSearchStore.setState({ operations: {} })
    useCheckStore.setState({ currentCheckId: 17, references: [{ ref_uid: 'row-1', status: 'error' }, { ref_uid: 'row-2', status: 'verified' }] })
    useHistoryStore.setState({ selectedCheckId: 17, selectedCheck: { id: 17, results: [{ ref_uid: 'row-1', status: 'error' }, { ref_uid: 'row-2', status: 'verified' }] } })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'batch-1', check_id: 17, reference_key: 'check:reextract-errors', status: 'running' })
    store.handleMessage({ type: 'reference_reextract_progress', operation_id: 'batch-1', check_id: 17,
      reference_key: 'check:reextract-errors', updated_reference_key: 'uid:row-1', sequence: 1,
      status: 'running', total: 1, completed: 1, reference: { ref_uid: 'row-1', status: 'verified' } })
    expect(useCheckStore.getState().references.map(ref => ref.status)).toEqual(['verified', 'verified'])
    expect(store.getForReference(17, 'check:reextract-errors').completed).toBe(1)
  })
  it('shows the first result of a reference the cancelled check never checked', () => {
    useReferenceSearchStore.setState({ operations: {} })
    useCheckStore.setState({ currentCheckId: null, references: [] })
    useHistoryStore.setState({ selectedCheckId: 17, selectedCheck: {
      id: 17, status: 'cancelled', total_refs: 3, refs_verified: 1,
      results: [{ index: 3, ref_uid: 'row-3', status: 'verified' }],
      unchecked_references: [{ index: 1, ref_uid: 'row-1', status: 'pending' }, { index: 2, ref_uid: 'row-2', status: 'pending' }],
    } })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'batch-1', check_id: 17, reference_key: 'check:reextract-errors', status: 'running' })
    store.handleMessage({ type: 'reference_reextract_progress', operation_id: 'batch-1', check_id: 17,
      reference_key: 'check:reextract-errors', updated_reference_key: 'uid:row-1', sequence: 1,
      status: 'running', total: 2, completed: 1, reference: { index: 1, ref_uid: 'row-1', status: 'verified' } })
    const check = useHistoryStore.getState().selectedCheck
    expect(check.results.map(ref => ref.ref_uid)).toEqual(['row-1', 'row-3'])
    expect(check.unchecked_references.map(ref => ref.ref_uid)).toEqual(['row-2'])
    expect(check.refs_verified).toBe(2)
  })

  beforeEach(() => {
    useReferenceSearchStore.setState({ operations: {} })
    useCheckStore.setState({ currentCheckId: 17, references: [{ id: 'ref-1', status: 'warning' }] })
    useHistoryStore.setState({
      selectedCheckId: 17,
      selectedCheck: { id: 17, results: [{ id: 'ref-1', status: 'warning' }] },
    })
  })

  it('tracks per-source progress and ignores older sequence numbers', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-1', session_id: 's-1', check_id: 17,
      reference_key: 'id:ref-1', status: 'queued' })
    store.handleMessage({ type: 'reference_search_source', operation_id: 'op-1',
      check_id: 17, reference_key: 'id:ref-1', sequence: 4,
      database: 'crossref', label: 'CrossRef', status: 'excluded_wrong_match',
      reason: 'title similarity is only 0.21',
      identity: { status: 'wrong_match', title_similarity: 0.21 } })
    store.handleMessage({ type: 'reference_search_source', operation_id: 'op-1',
      check_id: 17, reference_key: 'id:ref-1', sequence: 3,
      database: 'crossref', label: 'CrossRef', status: 'failed' })

    const operation = useReferenceSearchStore.getState().getForReference(17, 'id:ref-1')
    expect(operation.sources.crossref.status).toBe('excluded_wrong_match')
    expect(operation.sources.crossref.reason).toBe('title similarity is only 0.21')
    expect(operation.sources.crossref.identity.status).toBe('wrong_match')
    expect(operation.sequence).toBe(4)
  })

  it('patches the reference without changing the parent check lifecycle', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-1', session_id: 's-1', check_id: 17,
      reference_key: 'id:ref-1', status: 'running' })
    store.handleMessage({ type: 'reference_search_completed', operation_id: 'op-1',
      check_id: 17, reference_key: 'id:ref-1', sequence: 2,
      reference: { id: 'ref-1', status: 'verified' }, duration_ms: 100 })

    expect(useCheckStore.getState().references[0].status).toBe('verified')
    expect(useHistoryStore.getState().selectedCheck.results[0].status).toBe('verified')
    expect(useCheckStore.getState().status).not.toBe('completed')
  })

  it('ignores an older completed search result after a manual move', () => {
    const moved = { id: 'ref-1', status: 'warning', review_list: 'could_not_find', review_revision: 'newer-move' }
    useCheckStore.setState({ currentCheckId: 17, references: [moved] })
    useHistoryStore.setState({ selectedCheckId: 17, selectedCheck: { id: 17, results: [moved] } })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'old-search', check_id: 17, reference_key: 'id:ref-1', status: 'running' })
    store.applySnapshot({ operation_id: 'old-search', check_id: 17, reference_key: 'id:ref-1', status: 'completed',
      reference: { id: 'ref-1', status: 'verified', review_revision: 'earlier-move' } })

    expect(useHistoryStore.getState().selectedCheck.results[0]).toEqual(moved)
    expect(useCheckStore.getState().references[0]).toEqual(moved)
  })

  it('replaces old verification fields and invalidates cached details after a search finishes offscreen', () => {
    const old = { ref_uid: 'row-139', status: 'error', errors: [{ error_type: 'author' }], verified_authors: ['Wrong match'] }
    const fresh = { ref_uid: 'row-139', status: 'verified', errors: [], warnings: [] }
    const otherCheck = { id: 18, results: [] }
    const history = { id: 17, results: [old] }
    useHistoryStore.setState({
      history: [history], selectedCheckId: 18, selectedCheck: otherCheck,
      detailCache: { 17: { check: history, fetchedAt: Date.now() } },
    })
    useCheckStore.setState({ currentCheckId: 17, references: [old] })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-139', check_id: 17, reference_key: 'uid:row-139', status: 'running' })
    store.applySnapshot({ operation_id: 'op-139', check_id: 17, reference_key: 'uid:row-139', status: 'completed', reference: fresh })

    expect(useHistoryStore.getState().detailCache[17]).toBeUndefined()
    expect(useHistoryStore.getState().selectedCheck).toEqual(otherCheck)
    expect(useHistoryStore.getState().history[0].results[0]).toEqual(fresh)
    expect(useCheckStore.getState().references[0]).toEqual({ ...fresh, index: 0 })
  })

  it('keeps the final source summaries delivered with completion', () => {
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-final', session_id: 's-final', check_id: 17,
      reference_key: 'id:ref-1', status: 'running' })
    store.handleMessage({ type: 'reference_search_completed', operation_id: 'op-final',
      check_id: 17, reference_key: 'id:ref-1', sequence: 2,
      reference: { id: 'ref-1', status: 'verified' },
      sources: [{ database: 'crossref', label: 'CrossRef', status: 'matched',
        candidate: { title: 'Matched title', authors: ['Ada Lovelace'], year: 2024,
          url: 'https://doi.org/10.1000/example' } }],
      duration_ms: 100 })

    const operation = useReferenceSearchStore.getState().getForReference(17, 'id:ref-1')
    expect(operation.sources.crossref.candidate.authors).toEqual(['Ada Lovelace'])
    expect(operation.sources.crossref.candidate.url).toBe('https://doi.org/10.1000/example')
  })

  it('keeps duplicate citation indexes bound to the resolved row position', () => {
    const references = [
      { index: 26, title: 'Management Services', status: 'warning' },
      { index: 26, title: 'Kostenrechnung im Dienstleistungsbetrieb', status: 'unverified' },
    ]
    useCheckStore.setState({ currentCheckId: 17, references: references.map(row => ({ ...row })) })
    useHistoryStore.setState({
      selectedCheckId: 17,
      selectedCheck: { id: 17, results: references.map(row => ({ ...row })) },
    })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-duplicate', session_id: 's-duplicate', check_id: 17,
      reference_key: 'pos:1', status: 'running' })
    store.handleMessage({ type: 'reference_search_completed', operation_id: 'op-duplicate',
      check_id: 17, reference_key: 'pos:1', sequence: 2,
      reference: { index: 26, title: 'Kostenrechnung im Dienstleistungsbetrieb', status: 'verified' },
      duration_ms: 100 })

    expect(useCheckStore.getState().references.map(row => row.status)).toEqual(['warning', 'verified'])
    expect(useHistoryStore.getState().selectedCheck.results.map(row => row.title)).toEqual([
      'Management Services',
      'Kostenrechnung im Dienstleistungsbetrieb',
    ])
  })

  it('patches the durable uid row after list positions change', () => {
    const references = [
      { ref_uid: 'row-second', index: 26, title: 'Second work', status: 'warning' },
      { ref_uid: 'row-first', index: 26, title: 'First work', status: 'warning' },
    ]
    useCheckStore.setState({ currentCheckId: 17, references })
    const store = useReferenceSearchStore.getState()
    store.register({ operation_id: 'op-uid', session_id: 's-uid', check_id: 17,
      reference_key: 'uid:row-second', status: 'running' })
    store.handleMessage({ type: 'reference_search_completed', operation_id: 'op-uid',
      check_id: 17, reference_key: 'uid:row-second', sequence: 2,
      reference: { ...references[0], status: 'verified' }, duration_ms: 100 })

    expect(useCheckStore.getState().references[0].status).toBe('verified')
    expect(useCheckStore.getState().references[1].status).toBe('warning')
  })

  it.each([
    ['reverify', 'uid:removed', undefined, 'reference_search_completed'],
    ['deep-search', 'pos:0', 'removed', 'reference_search_completed'],
    ['deep-search', 'id:14', 'removed', 'snapshot'],
    ['reverify', 'index:1', 'removed', 'snapshot'],
    ['reverify', 'uid:replacement', 'removed', 'snapshot'],
  ])('does not retarget %s from %s with result UID %s (%s)', (operationType, referenceKey, uid, delivery) => {
    const neighbor = { ref_uid: 'replacement', id: 14, index: 1, title: 'Same title', status: 'warning' }
    const history = { id: 17, results: [neighbor] }
    useCheckStore.setState({ currentCheckId: 17, references: [neighbor] })
    useHistoryStore.setState({ history: [history], selectedCheckId: 17, selectedCheck: history })
    const store = useReferenceSearchStore.getState()
    const payload = { operation_id: 'late', operation_type: operationType, check_id: 17, reference_key: referenceKey }
    store.register({ ...payload, status: 'running' })
    const reference = { title: neighbor.title, id: neighbor.id, index: neighbor.index,
      ...(uid && { ref_uid: uid }), status: 'verified' }
    if (delivery === 'snapshot') store.applySnapshot({ ...payload, status: 'completed', reference })
    else store.handleMessage({ ...payload, type: delivery, sequence: 2, reference })

    expect(store.getForReference(17, referenceKey).status).toBe('completed')
    expect(useCheckStore.getState().references).toEqual([neighbor])
    expect(useHistoryStore.getState().selectedCheck.results).toEqual([neighbor])
    expect(useHistoryStore.getState().history[0].results).toEqual([neighbor])
  })

  it('uses the returned UID even when an older position still matches the returned ID', () => {
    const neighbor = { ref_uid: 'replacement', id: 14, title: 'Duplicate', status: 'warning' }
    const target = { ref_uid: 'target', id: 15, title: 'Duplicate', status: 'error' }
    useCheckStore.setState({ currentCheckId: 17, references: [neighbor, target] })
    const selected = { id: 17, results: [target, neighbor] }
    useHistoryStore.setState({ history: [selected], selectedCheckId: 17, selectedCheck: selected })
    const store = useReferenceSearchStore.getState()
    const payload = { operation_id: 'moved', check_id: 17, reference_key: 'pos:0' }
    store.applySnapshot({ ...payload, status: 'completed', reference: { ...target, id: 14, status: 'verified' } })

    expect(useCheckStore.getState().references.map(row => row.status)).toEqual(['warning', 'verified'])
    expect(useHistoryStore.getState().history[0].results.map(row => row.status)).toEqual(['verified', 'warning'])
    expect(useHistoryStore.getState().selectedCheck.results.map(row => row.status)).toEqual(['verified', 'warning'])
  })
})
