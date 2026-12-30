import { describe, it, expect, beforeEach, vi } from 'vitest'
import { renderHook, act } from '@testing-library/react'

describe('useCheckStore', () => {
  beforeEach(() => {
    vi.resetModules()
  })

  it('should initialize with idle status', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    expect(result.current.status).toBe('idle')
    expect(result.current.sessionId).toBeNull()
    expect(result.current.references).toEqual([])
    expect(result.current.progress).toBe(0)
  })

  it('should have startCheck method', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    expect(typeof result.current.startCheck).toBe('function')
  })

  it('should set status to checking when startCheck is called', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    act(() => {
      result.current.startCheck('test-session-123')
    })
    
    expect(result.current.status).toBe('checking')
    expect(result.current.sessionId).toBe('test-session-123')
  })

  it('should have reset method', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    expect(typeof result.current.reset).toBe('function')
  })

  it('should reset state when reset is called', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    // Set some state
    act(() => {
      result.current.startCheck('test-session-123')
    })
    expect(result.current.status).toBe('checking')
    
    // Reset
    act(() => {
      result.current.reset()
    })
    
    expect(result.current.status).toBe('idle')
    expect(result.current.sessionId).toBeNull()
  })

  it('should handle WebSocket messages', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    expect(typeof result.current.handleWebSocketMessage).toBe('function')
  })

  it('should update progress on progress message', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    act(() => {
      result.current.startCheck('test-session-123')
    })
    
    act(() => {
      result.current.handleWebSocketMessage({
        type: 'progress',
        percent: 50,
      })
    })
    
    expect(result.current.progress).toBe(50)
  })

  it('should set error on error message', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    act(() => {
      result.current.startCheck('test-session-123')
    })
    
    act(() => {
      result.current.handleWebSocketMessage({
        type: 'error',
        message: 'Something went wrong',
      })
    })
    
    expect(result.current.status).toBe('error')
    expect(result.current.error).toBe('Something went wrong')
  })

  it('should set completed status on completed message', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { result } = renderHook(() => useCheckStore())
    
    act(() => {
      result.current.startCheck('test-session-123')
    })
    
    act(() => {
      result.current.handleWebSocketMessage({
        type: 'completed',
      })
    })
    
    expect(result.current.status).toBe('completed')
  })

  it('does not merge duplicate citation indexes into the wrong row', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    useCheckStore.setState({
      references: [
        { ref_uid: 'row-first', index: 26, title: 'First', status: 'verified' },
        { ref_uid: 'row-second', index: 26, title: 'Second', status: 'warning' },
      ],
    })

    act(() => {
      useCheckStore.getState().setReferences([
        { ref_uid: 'row-first', index: 26, title: 'First', status: 'pending' },
        { ref_uid: 'row-second', index: 26, title: 'Second', status: 'pending' },
      ])
    })

    expect(useCheckStore.getState().references.map(row => row.title)).toEqual(['First', 'Second'])
    expect(useCheckStore.getState().references.map(row => row.status)).toEqual(['verified', 'warning'])
  })

  it('keeps the server-reported start phase when adopting a running check after reload', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    useCheckStore.getState().adoptSession({ id: 8, session_id: 'phase', status: 'in_progress', status_message: 'Extracting text from file...' })
    expect(useCheckStore.getState().statusMessage).toBe('Extracting text from file...')
  })

  it('reconciles compact history by UID before and after the reconnect snapshot', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { useHistoryStore } = await import('./useHistoryStore')
    const store = useCheckStore.getState()
    const b = { ref_uid: 'b', index: 2, title: 'B', status: 'verified' }
    const check = { id: 7, session_id: 'scan', results: [b], total_refs: 2, status: 'in_progress' }
    store.registerSession('scan', 7)
    store.adoptSession(check)
    useHistoryStore.setState({ history: [check], selectedCheck: check, selectedCheckId: 7 })
    const frame = (type, data) => ({ type, session_id: 'scan', check_id: 7, ...data })
    const a = { ref_uid: 'a', index: 1, title: 'A', status: 'warning' }
    store.flushBatchedMessages([frame('reference_result', a), frame('scan_reference_snapshot', {
      references: [{ ...a, status: 'pending' }, b],
    })])
    for (const rows of [useCheckStore.getState().references, useHistoryStore.getState().selectedCheck.results]) {
      expect(rows.map(({ ref_uid, status }) => [ref_uid, status])).toEqual([['a', 'warning'], ['b', 'verified']])
    }
  })

  it('merges polled and history results by UID without regressing verdicts', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { useHistoryStore } = await import('./useHistoryStore')
    useCheckStore.setState({ references: [
      { ref_uid: 'a', index: 0, scan_position: 0, status: 'verified' },
      { ref_uid: 'b', index: 1, scan_position: 1, status: 'checking' },
    ] })
    useCheckStore.getState().mergePolledReferences([
      { ref_uid: 'b', index: 2, status: 'warning' }, { ref_uid: 'a', index: 1, status: 'pending' },
    ])
    expect(useCheckStore.getState().references.map(r => [r.ref_uid, r.status])).toEqual([['a', 'verified'], ['b', 'warning']])

    const check = { id: 9, status: 'in_progress', results: [{ ref_uid: 'b', index: 2, status: 'verified' }] }
    useHistoryStore.setState({ history: [check], selectedCheck: check, selectedCheckId: 9, detailCache: { 9: { check } } })
    useHistoryStore.getState().mergeHistoryScanReferences(9, [{ type: 'reference_result', data: { ref_uid: 'a', index: 1, status: 'error' } }])
    const state = useHistoryStore.getState()
    for (const rows of [state.history[0].results, state.selectedCheck.results]) {
      expect(rows.map(r => [r.ref_uid, r.status])).toEqual([['a', 'error'], ['b', 'verified']])
    }
    expect(state.detailCache[9]).toBeUndefined()
    useHistoryStore.setState({ history: [{ ...check, status: 'completed' }], selectedCheck: null })
    useHistoryStore.getState().mergeHistoryScanReferences(9, [{ type: 'reference_result', data: { ref_uid: 'c', index: 3 } }])
    expect(useHistoryStore.getState().history[0].results).toHaveLength(1)
  })

  it('lets a reconnected scan snapshot settle a provisional row without regressing it later', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const provisional = { ref_uid: 'a', index: 1, title: 'A', status: 'unverified',
      errors: [{ error_type: 'unverified', verification_reason: 'timeout' }] }
    const noMatch = { ...provisional, errors: [{ error_type: 'unverified', verification_reason: 'no_match' }] }
    useCheckStore.setState({ references: [{ ...provisional, index: 0, scan_position: 0 }] })

    useCheckStore.getState().mergePolledReferences([noMatch])
    useCheckStore.getState().mergePolledReferences([provisional])

    expect(useCheckStore.getState().references).toEqual([{ ...noMatch, index: 0, scan_position: 0 }])
  })

  it('lets a reconnected scan snapshot settle a row whose cited page asked for a pause', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const limited = { ref_uid: 'a', index: 1, title: 'A', status: 'unverified',
      errors: [{ error_type: 'unverified', verification_reason: 'url_access_failed', http_status: 429 }] }
    const verified = { ...limited, status: 'verified', errors: [] }
    useCheckStore.setState({ references: [{ ...limited, index: 0, scan_position: 0 }] })

    useCheckStore.getState().mergePolledReferences([verified])
    useCheckStore.getState().mergePolledReferences([limited])

    expect(useCheckStore.getState().references).toEqual([{ ...verified, index: 0, scan_position: 0 }])
  })

  it.each([
    ['judged', { user_verdict: { verdict: 'correct' } }],
    ['moved to a list', { review_list: 'checked' }],
    ['reviewed', { review_revision: 2 }],
    ['corrected', { correction_applied: true }],
    ['edited', { title: 'Edited', manual_edit: { original: { title: 'A' } } }],
    ['confirmed although the page was limited', { status: 'verified' }],
    ['found with a warning although the page was limited', { status: 'warning', warnings: [{ error_type: 'year' }] }],
  ])('keeps a row that was %s when an older snapshot arrives', async (_change, change) => {
    const { useCheckStore } = await import('./useCheckStore')
    const errors = reason => [{ error_type: 'unverified', verification_reason: reason, http_status: 429 }]
    for (const reason of ['url_access_failed', 'provider_failure']) {
      const limited = { ref_uid: 'a', index: 1, title: 'A', status: 'unverified', errors: errors(reason) }
      const current = { ...limited, ...change, index: 0, scan_position: 0 }
      for (const older of [{ ...limited, errors: errors('url_access_failed') }, { ...limited, status: 'verified', errors: [] }]) {
        useCheckStore.setState({ references: [current] })
        useCheckStore.getState().mergePolledReferences([older])
        expect(useCheckStore.getState().references).toEqual([current])
      }
    }
  })

  it('routes database progress by check, session and UID without changing verdicts', async () => {
    const { logger } = await import('../utils/logger')
    const warn = vi.spyOn(logger, 'warn')
    const { useCheckStore } = await import('./useCheckStore')
    const store = useCheckStore.getState
    const send = (session_id, check_id, sequence, done) => store().handleWebSocketMessage({
      type: 'reference_database_progress', session_id, check_id, sequence,
      references: [{ ref_uid: 'same-uid', done, total: 3 }],
    })
    store().startCheck('scan', 7)
    store().registerSession('other', 8)
    useCheckStore.setState({ references: [{ ref_uid: 'same-uid', status: 'pending' }] })
    send('scan', 7, 2, 2)
    send('scan', 7, 1, 1)
    send('other', 7, 8, 3)
    send('other', 8, 1, 0)
    expect(store().databaseProgress[7].rows.get('same-uid')).toEqual({ done: 2, total: 3 })
    expect(store().databaseProgress[8].rows.get('same-uid')).toEqual({ done: 0, total: 3 })
    expect(store().references[0].status).toBe('pending')
    store().unregisterSession('scan')
    send('scan', 7, 3, 3)
    expect(store().databaseProgress[7]).toBeUndefined()
    store().registerSession('new-scan', 7)
    send('new-scan', 7, 1, 0)
    expect(store().databaseProgress[7].rows.get('same-uid')).toEqual({ done: 0, total: 3 })
    store().startCheck('new-scan', 7)
    store().flushBatchedMessages([{ type: 'reference_database_progress', session_id: 'new-scan', check_id: 7,
      sequence: 2, references: [{ ref_uid: 'same-uid', done: 1, total: 3 }] }])
    expect(store().databaseProgress[7].rows.get('same-uid')).toEqual({ done: 1, total: 3 })
    // QA B13: live telemetry is a known frame, never an "Unknown message type".
    expect(warn.mock.calls.filter(([, text]) => String(text).startsWith('Unknown message type'))).toEqual([])
  })

  it('keeps availability with the correct run across concurrent sessions and later progress', async () => {
    const { useCheckStore } = await import('./useCheckStore')
    const { useHistoryStore } = await import('./useHistoryStore')
    const current = [{ provider: 'crossref', status: 'ok' }]
    const other = [{ provider: 'dblp', status: 'timeout' }]
    useCheckStore.getState().startCheck('current-session', 7)
    useCheckStore.getState().registerSession('other-session', 8)
    useHistoryStore.setState({ history: [{ id: 7 }, { id: 8 }], selectedCheckId: 7, selectedCheck: { id: 7 } })
    useCheckStore.getState().handleWebSocketMessage({ type: 'provider_health', session_id: 'current-session', providers: current })
    useCheckStore.getState().handleWebSocketMessage({ type: 'provider_health', session_id: 'other-session', providers: other })
    useCheckStore.getState().handleWebSocketMessage({ type: 'progress', session_id: 'current-session', message: 'Verifying references', percent: 30 })
    expect(useCheckStore.getState().providerHealth).toEqual(current)
    expect(useHistoryStore.getState().history.find(row => row.id === 8).provider_health).toEqual(other)
    expect(useHistoryStore.getState().selectedCheck.provider_health).toEqual(current)
    expect(useCheckStore.getState().statusMessage).toBe('Verifying references')
    useCheckStore.getState().reset()
    expect(useCheckStore.getState().providerHealth).toBeNull()
  })
})
