import { describe, expect, it } from 'vitest'
import { mergeScanReferences } from './scanReferences'

const view = rows => rows.map(({ ref_uid, title, status }) => [ref_uid ?? title, status])

describe('mergeScanReferences', () => {
  it('does not duplicate legacy rows without UID or live position', () => {
    const legacy = [{ title: 'A', status: 'pending' }, { title: 'B', status: 'verified' }]
    const rows = mergeScanReferences(legacy, [{ type: 'references_extracted', data: {
      references: [{ title: 'A' }, { title: 'B' }],
    } }])
    expect(view(rows)).toEqual([['A', 'pending'], ['B', 'verified']])
  })

  it('places UID results by stream position, never by compact array slot', () => {
    const compact = [{ ref_uid: 'b', index: 2, status: 'verified' }]
    const rows = mergeScanReferences(compact, [
      { type: 'reference_result', data: { ref_uid: 'a', index: 1, status: 'warning' } },
      { type: 'checking_reference', data: { ref_uid: 'b', index: 2 } },
    ])
    expect(view(rows)).toEqual([['a', 'warning'], ['b', 'verified']])
  })
})
