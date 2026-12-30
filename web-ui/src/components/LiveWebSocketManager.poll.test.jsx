import { act, render } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LiveWebSocketManager from './LiveWebSocketManager'
import { createWebSocket, getCheckDetail, getHistory } from '../utils/api'
import { useCheckStore } from '../stores/useCheckStore'

vi.mock('../utils/api', () => ({ createWebSocket: vi.fn(), getCheckDetail: vi.fn(), getHistory: vi.fn() }))

const pendingRow = { ref_uid: 'a', status: 'pending' }
const verifiedRow = { ...pendingRow, status: 'verified' }

beforeEach(() => {
  vi.useFakeTimers()
  vi.resetAllMocks()
  getHistory.mockResolvedValue({ data: [] })
  createWebSocket.mockReturnValue({ close: vi.fn() })
  useCheckStore.setState({ currentCheckId: 21, sessionId: 'session-A', activeSessions: ['session-A'],
    sessionToCheckMap: { 'session-A': 21 }, status: 'checking', paperTitle: 'Paper A', completedCheckId: null,
    references: [pendingRow], stats: { processed_refs: 0 } })
})

afterEach(() => vi.useRealTimers())

it.each([['completed', 22], ['completed', 21], ['in_progress', 22]])(
  'does not apply an old %s poll to the new session (check %s)', async (status, nextId) => {
    let answer
    getCheckDetail.mockReturnValueOnce(new Promise(resolve => { answer = resolve }))
    render(<LiveWebSocketManager />)
    await act(() => vi.advanceTimersByTimeAsync(20_000))
    expect(getCheckDetail).toHaveBeenCalledWith(21)

    const current = [{ ref_uid: 'b', status: 'pending' }]
    act(() => useCheckStore.setState({ currentCheckId: nextId, sessionId: 'session-B', status: 'checking',
      activeSessions: ['session-B'], sessionToCheckMap: { 'session-B': nextId }, paperTitle: 'Paper B', references: current }))
    await act(async () => answer({ data: { id: 21, session_id: 'session-A', status, paper_title: 'Paper A',
      total_refs: 1, results: [verifiedRow] } }))

    expect(useCheckStore.getState()).toMatchObject({ currentCheckId: nextId, sessionId: 'session-B',
      paperTitle: 'Paper B', status: 'checking', references: current, completedCheckId: null, stats: { processed_refs: 0 } })
  },
)

it('still recovers a completed check if its WebSocket stalled and its session is current', async () => {
  getCheckDetail.mockResolvedValueOnce({ data: { id: 21, session_id: 'session-A', status: 'completed',
    total_refs: 1, results: [verifiedRow] } })
  render(<LiveWebSocketManager />)
  await act(() => vi.advanceTimersByTimeAsync(20_000))
  expect(getCheckDetail).toHaveBeenCalledTimes(1)
  expect(useCheckStore.getState()).toMatchObject({ currentCheckId: 21, sessionId: 'session-A',
    status: 'completed', completedCheckId: 21, references: [verifiedRow], stats: { processed_refs: 1 } })
})
