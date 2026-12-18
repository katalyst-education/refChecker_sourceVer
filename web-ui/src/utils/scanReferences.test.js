import { describe, expect, it } from 'vitest'
import { mergeScanReferences, savedCheckReferences, withFirstReferenceCheck } from './scanReferences'

const view = rows => rows.map(({ ref_uid, title, status }) => [ref_uid ?? title, status])

describe('savedCheckReferences', () => {
  it('shows unchecked references of a cancelled check in document order', () => {
    const check = {
      results: [{ index: 3, ref_uid: 'c', status: 'verified' }, { index: 2, ref_uid: 'b', status: 'error' }],
      unchecked_references: [{ index: 1, ref_uid: 'a', status: 'pending' }],
    }
    expect(savedCheckReferences(check).map(ref => ref.ref_uid)).toEqual(['a', 'b', 'c'])
  })

  it('keeps saved results unchanged without unchecked references', () => {
    const results = [{ index: 2, ref_uid: 'b' }, { index: 1, ref_uid: 'a' }]
    expect(savedCheckReferences({ results })).toBe(results)
  })
})

describe('withFirstReferenceCheck', () => {
  // A cancelled scan saves its results in completion order.
  const check = {
    results: [{ index: 3, ref_uid: 'c', status: 'verified' }, { index: 1, ref_uid: 'a', status: 'error' }],
    unchecked_references: [{ index: 2, ref_uid: 'b', status: 'pending' }, { index: 4, ref_uid: 'd', status: 'pending' }],
  }

  it('moves the first result of an unchecked reference into the results in document order', () => {
    const moved = withFirstReferenceCheck(check, { index: 2, ref_uid: 'b', status: 'verified' })
    expect(moved.results.map(ref => ref.ref_uid)).toEqual(['a', 'b', 'c'])
    expect(moved.unchecked_references).toEqual([{ index: 4, ref_uid: 'd', status: 'pending' }])
    expect(view(savedCheckReferences(moved))).toEqual([['a', 'error'], ['b', 'verified'], ['c', 'verified'], ['d', 'pending']])
  })

  it('keeps the document order when the last unchecked reference was checked', () => {
    const last = { ...check, unchecked_references: check.unchecked_references.slice(0, 1) }
    const moved = withFirstReferenceCheck(last, { index: 2, ref_uid: 'b', status: 'warning' })
    expect(view(savedCheckReferences(moved))).toEqual([['a', 'error'], ['b', 'warning'], ['c', 'verified']])
  })

  it('does not apply to a reference that is not among the unchecked ones', () => {
    expect(withFirstReferenceCheck(check, { index: 3, ref_uid: 'c', status: 'error' })).toBeNull()
    expect(withFirstReferenceCheck({ results: check.results }, { index: 2, ref_uid: 'b', status: 'verified' })).toBeNull()
    expect(withFirstReferenceCheck(check, previous => previous)).toBeNull()
  })
})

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
