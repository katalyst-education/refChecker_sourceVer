import { describe, expect, it } from 'vitest'
import { exportReferenceAsPlainText } from '../../utils/formatters'
import { externalUrl, formatAuthors, isVerified, pageSummary, referenceMeta, searchUrl, storedVerdict } from './libraryModel'

describe('libraryModel', () => {
  it('shortens author lists from JSON and keeps plain text', () => {
    expect(formatAuthors('["Vaswani, A.", "Shazeer, N.", "Parmar, N.", "Uszkoreit, J."]')).toBe('Vaswani, A., Shazeer, N., Parmar, N. et al.')
    expect(formatAuthors('Hattie, J.')).toBe('Hattie, J.')
    expect(formatAuthors('[broken')).toBe('[broken')
    expect(formatAuthors(null)).toBe('')
  })

  it.each([
    [['Page, M. J.', 'et al']],
    [['Example, A.', 'Sample, B.', 'et al.']],
    [['Example, A.', 'Sample, B.', 'Tester, C.', 'et al']],
  ])('prints the shortened list %j as the check does', authors => {
    const row = formatAuthors(JSON.stringify(authors))
    expect(row).toMatch(/ et al\.$/)
    expect(exportReferenceAsPlainText({ authors, title: 'Synthetic widgets' })).toBe(row + ' Synthetic widgets.')
  })

  it('treats only the stored verdict "verified" as verified', () => {
    expect(isVerified({ status: 'verified' })).toBe(true)
    expect(isVerified({ status: 'warning' })).toBe(false)
    expect(isVerified({ status: '' })).toBe(false)
  })

  it('keeps a stored verdict that says more than verified or unverified', () => {
    expect(storedVerdict({ status: 'warning' })).toBe('warning')
    expect(storedVerdict({ status: 'error' })).toBe('error')
    expect(storedVerdict({ status: 'verified' })).toBe('')
    expect(storedVerdict({ status: 'unverified' })).toBe('')
    expect(storedVerdict({ status: null })).toBe('')
  })

  it('builds the meta line and says when no record was found', () => {
    expect(referenceMeta({ status: 'verified', authors: '["Hattie, J."]', year: 2009, venue: 'Routledge' })).toBe('Hattie, J. · 2009 · Routledge')
    expect(referenceMeta({ status: 'unverified', authors: 'Hofer, S.', year: 2020 })).toBe('Hofer, S. · 2020 · no record found')
    expect(referenceMeta({ status: 'error', authors: 'Hofer, S.', year: 2020, matched_db: 'Crossref' })).toBe('Hofer, S. · 2020')
  })

  it('names an outage instead of a missing record when a source did not answer', () => {
    const row = { status: 'unverified', authors: 'Hofer, S.', year: 2020, source_unavailable: true }
    expect(referenceMeta(row)).toBe('Hofer, S. · 2020 · Source unavailable')
    expect(referenceMeta({ ...row, venue: 'BMJ' })).toBe('Hofer, S. · 2020 · BMJ · Source unavailable')
    expect(referenceMeta({ ...row, source_unavailable: false })).toBe('Hofer, S. · 2020 · no record found')
    expect(referenceMeta({ ...row, source_unavailable: false, venue: 'BMJ' })).toBe('Hofer, S. · 2020 · BMJ · no record found')
    expect(referenceMeta({ ...row, source_unavailable: false, venue: 'BMJ', status: 'verified' })).toBe('Hofer, S. · 2020 · BMJ')
    expect(referenceMeta({ ...row, venue: 'BMJ', matched_db: 'Crossref' })).toBe('Hofer, S. · 2020 · BMJ')
  })

  it('names no reason for a row whose check did not end or that found something', () => {
    const row = { authors: 'Hofer, S.', year: 2020, venue: 'BMJ', source_unavailable: true }
    for (const status of ['pending', 'unchecked', 'cancelled', 'check_failed', 'verified', 'suggestion']) {
      expect(referenceMeta({ ...row, status })).toBe('Hofer, S. · 2020 · BMJ')
    }
    // A cited page can confirm the title and leave a warning without naming a database.
    expect(referenceMeta({ ...row, status: 'warning', source_unavailable: false })).toBe('Hofer, S. · 2020 · BMJ')
    expect(referenceMeta({ ...row, status: 'error' })).toBe('Hofer, S. · 2020 · BMJ · Source unavailable')
    expect(referenceMeta({ ...row, status: 'error', source_unavailable: false })).toBe('Hofer, S. · 2020 · BMJ · no record found')
  })

  it('does not say that no record was found when the cited page could not be read', () => {
    const row = { status: 'unverified', authors: 'Hofer, S.', year: 2020, source_unavailable: false, page_unreadable: true }
    expect(referenceMeta(row)).toBe('Hofer, S. · 2020 · Could not verify')
    expect(referenceMeta({ ...row, venue: 'Project site' })).toBe('Hofer, S. · 2020 · Project site · Could not verify')
    expect(referenceMeta({ ...row, source_unavailable: true })).toBe('Hofer, S. · 2020 · Source unavailable')
    expect(referenceMeta({ ...row, status: 'verified' })).toBe('Hofer, S. · 2020')
  })

  it('links to DOI, arXiv or the verified URL, and never guesses a search link', () => {
    expect(externalUrl({ doi: 'https://doi.org/10.1/abc' })).toBe('https://doi.org/10.1/abc')
    expect(externalUrl({ arxiv_id: '1706.03762' })).toBe('https://arxiv.org/abs/1706.03762')
    expect(externalUrl({ verified_url: 'https://example.org/p' })).toBe('https://example.org/p')
    expect(externalUrl({ verified_url: 'javascript:alert(1)', title: 'Only a title' })).toBeNull()
    expect(searchUrl({ title: 'Only a title' })).toBe('https://www.semanticscholar.org/search?q=Only%20a%20title')
    expect(searchUrl({})).toBeNull()
  })

  it('describes the visible range and page', () => {
    expect(pageSummary({ offset: 0, shown: 25, matched: 1284 })).toEqual({ range: '1–25 of 1,284 references', page: 'Page 1 of 52', hasPrevious: false, hasNext: true })
    expect(pageSummary({ offset: 1275, shown: 9, matched: 1284 })).toMatchObject({ range: '1,276–1,284 of 1,284 references', page: 'Page 52 of 52', hasPrevious: true, hasNext: false })
    expect(pageSummary({ offset: 0, shown: 1, matched: 1 })).toMatchObject({ range: '1–1 of 1 reference', page: 'Page 1 of 1' })
    expect(pageSummary({ offset: 0, shown: 0, matched: 0 })).toMatchObject({ range: '0 of 0 references', hasNext: false })
    // A search or filter without matches still names the size of the library.
    expect(pageSummary({ offset: 0, shown: 0, matched: 0, total: 49 })).toMatchObject({ range: '0 of 49 references', page: 'Page 1 of 1', hasNext: false })
    expect(pageSummary({ offset: 0, shown: 2, matched: 2, total: 49 })).toMatchObject({ range: '1–2 of 2 references' })
  })
})
