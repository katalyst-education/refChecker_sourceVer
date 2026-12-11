import { describe, expect, it } from 'vitest'
import { folderDocuments, folderMeta, folderSummary } from './folderModel'

const check = (id, statuses) => ({
  id, paper_title: 'Doc ' + id, status: 'completed', total_refs: statuses.length,
  results: statuses.map(status => ({ status, errors: status === 'unverified' ? [{ error_type: 'unverified' }] : [], warnings: status === 'warning' ? [{ warning_type: 'year' }] : [] })),
})
const listed = (item) => ({ id: item.id, paper_title: item.paper_title, status: item.status, total_refs: item.total_refs })

describe('folderModel', () => {
  it('describes a folder with its term and document count', () => {
    expect(folderMeta({ term: 'Winter term 2026/27', check_count: 6 })).toBe('Winter term 2026/27 · 6 documents')
    expect(folderMeta({ term: null, check_count: 1 })).toBe('1 document')
    expect(folderMeta({})).toBe('0 documents')
  })

  it('orders documents: not found first (most first), then questions, then the rest as listed', () => {
    const recent = [
      check(1, ['verified']),
      check(2, ['warning', 'verified']),
      check(3, ['unverified', 'verified']),
      check(4, ['unverified', 'unverified', 'warning']),
      check(5, ['warning', 'warning']),
      check(6, ['verified', 'verified']),
    ]
    const documents = folderDocuments(recent.map(listed), recent)
    expect(documents.map(entry => entry.check.id)).toEqual([4, 3, 5, 2, 1, 6])
    expect(documents[0]).toMatchObject({ title: 'Doc 4', totalRefs: 3 })
  })

  it('keeps a document without a Recent entry free of a result and withholds the folder summary', () => {
    const known = check(1, ['verified'])
    const documents = folderDocuments([listed(known), { id: 9, paper_title: 'Old', status: 'completed', total_refs: 12 }], [known])
    expect(documents.find(entry => entry.check.id === 9)).toMatchObject({ summary: null, description: null, totalRefs: 12, title: 'Old' })
    expect(folderSummary(documents)).toBeNull()
    expect(folderSummary([])).toBeNull()
  })

  it('sums the documents for the open folder', () => {
    const recent = [check(1, ['verified', 'unverified']), check(2, ['verified'])]
    const result = folderSummary(folderDocuments(recent.map(listed), recent))
    expect(result.summary.counts).toMatchObject({ verified: 2, unverified: 1 })
    expect(result.description.headline).toBe('1 reference likely doesn’t exist.')
    expect(result.description.detail).toContain('in 1 of 2 documents')
  })
})
