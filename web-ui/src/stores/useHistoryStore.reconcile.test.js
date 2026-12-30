import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../utils/api', () => ({
  getHistory: vi.fn(() => Promise.resolve({ data: [] })),
  getCheckDetail: vi.fn(() => Promise.resolve({ data: {} })),
}))

// History rows saved as in_progress are reconciled with their detail on load.
// Older detail responses carry no processed_refs; a completed check must not
// then look as if none of its references had been checked.
const inProgressRow = {
  id: 99, paper_title: 'Reconciled Paper', status: 'in_progress', session_id: 'session-99',
  total_refs: 14, errors_count: 1, warnings_count: 0, unverified_count: 0,
}
const completedDetail = { ...inProgressRow, status: 'completed', results: [] }
delete completedDetail.session_id

describe('history reconciliation with the check detail', () => {
  beforeEach(() => {
    vi.resetModules()
  })

  it('counts a completed check without processed_refs as fully processed', async () => {
    const { reconciledProcessedRefs } = await import('./useHistoryStore')
    expect(reconciledProcessedRefs(completedDetail, [])).toBe(14)
    expect(reconciledProcessedRefs({ ...completedDetail, processed_refs: 9 }, [])).toBe(9)
    const running = [{ status: 'verified' }, { status: 'pending' }, { status: 'checking' }, { status: 'error' }]
    expect(reconciledProcessedRefs({ status: 'in_progress', total_refs: 14 }, running)).toBe(2)
    expect(reconciledProcessedRefs({ status: 'cancelled', total_refs: 14 }, [])).toBe(0)
  })

  it.each(['initializeWithPlaceholder', 'fetchHistory'])('%s stores the completed detail with all references processed', async (action) => {
    const api = await import('../utils/api')
    api.getHistory.mockResolvedValue({ data: [inProgressRow] })
    api.getCheckDetail.mockResolvedValue({ data: completedDetail })
    const { useHistoryStore } = await import('./useHistoryStore')
    await useHistoryStore.getState()[action]()
    const row = useHistoryStore.getState().history.find(item => item.id === 99)
    expect(row).toMatchObject({ status: 'completed', total_refs: 14, processed_refs: 14 })
  })
})
