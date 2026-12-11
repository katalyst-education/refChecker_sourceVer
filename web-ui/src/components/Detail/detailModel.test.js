import { describe, expect, it } from 'vitest'
import { buildDetailRows, countStatuses, deepSearchState, entrySegments, matchesView, paperItems } from './detailModel'

const reference = (number, fields = {}) => ({
  ref_uid: 'r' + number, entry_number: number, title: 'Paper ' + number, status: 'verified', ...fields,
})

const warning = { warnings: [{ warning_type: 'year' }] }

describe('check detail model', () => {
  it('counts references by effective status, including listed references and unchecked rows', () => {
    const rows = buildDetailRows([
      reference(1, { ...warning, errors: [{ error_type: 'title' }] }),
      reference(2, { ...warning, review_list: 'review' }),
      reference(4, { _pre_correction: { title: 'Old' } }),
      reference(7, { status: 'pending' }),
      reference(9, { ...warning, status: 'unverified' }),
      reference(12),
    ])
    expect(rows.map(({ number }) => number)).toEqual([1, 2, 4, 7, 9, 12])
    expect(countStatuses(rows)).toEqual({ verified: 1, corrected: 1, warning: 1, error: 1, unverified: 1, 'not-checked': 1 })
    expect(rows.filter(row => matchesView(row, { listId: 'review', status: 'warning' })).map(row => row.number)).toEqual([2])
    expect(rows.filter(row => matchesView(row, { listId: 'review', status: 'error' }))).toEqual([])
  })

  it('expands a selected reference even inside a previously collapsed verified run', () => {
    const rows = buildDetailRows(Array.from({ length: 15 }, (_, i) => reference(i + 1)))
    expect(paperItems(rows).filter(item => item.type === 'gap').map(item => item.rows.length)).toEqual([13])
    const selected = rows[7]
    const withSelection = paperItems(rows, { selectedId: selected.id })
    expect(withSelection.filter(item => item.type === 'entry').map(item => item.row.number)).toEqual([1, 7, 8, 9, 15])
    expect(paperItems(rows, { expandAll: true }).map(item => item.row.number)).toEqual(rows.map(row => row.number))
  })

  it('keeps the original and updated fields as distinct diff segments', () => {
    const raw = { title: 'Paper A', authors: ['A. Author'], year: 2020, venue: 'Old Venue' }
    const updated = { ...raw, venue: 'New Venue' }
    const [row] = buildDetailRows([reference(1, { ...updated, cited_metadata: updated, _pre_correction: { ...raw, cited_metadata: raw } })])
    const parts = entrySegments(row, 'ieee')
    expect(parts.find(part => part.kind === 'del').text).toContain('Old')
    expect(parts.find(part => part.kind === 'ins').text).toContain('New')
    expect(parts.find(part => part.kind === 'plain').text).toContain('Paper A')
  })

  it('distinguishes an active, completed and failed all-database operation from a standard check', () => {
    const operation = { operation_type: 'search-all', configured_sources: ['a', 'b'], sources: { a: { status: 'no_match' } } }
    expect(deepSearchState({ ...operation, status: 'cancelling' })).toEqual({ kind: 'running', total: 2, done: 1, cancelling: true })
    expect(deepSearchState({ ...operation, status: 'completed', reference: reference(1, warning) })).toEqual({ kind: 'none', total: 2 })
    const match = reference(1)
    expect(deepSearchState({ ...operation, status: 'completed', reference: match })).toEqual({ kind: 'better', total: 2, reference: match })
    expect(deepSearchState({ ...operation, status: 'error', error_message: 'Service unavailable' })).toEqual({ kind: 'stopped', total: 2, message: 'Service unavailable' })
    expect(deepSearchState({ operation_type: 'verify', status: 'completed' })).toBeNull()
  })
})
