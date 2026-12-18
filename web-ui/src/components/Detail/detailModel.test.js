import { describe, expect, it } from 'vitest'
import { bannerFor, buildDetailRows, contextMarker, countStatuses, deepSearchState, entrySegments, matchesView, paperItems, startPhaseText, verifiedAuthorsOffer } from './detailModel'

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
    expect(rows.map(row => row.label.sourceNumber)).toEqual([1, 2, 4, 7, 9, 12])
    expect(countStatuses(rows)).toEqual({ verified: 1, corrected: 1, warning: 1, error: 1, unverified: 1, 'not-checked': 1 })
    expect(rows.filter(row => matchesView(row, { listId: 'review', status: 'warning' })).map(row => row.label.sourceNumber)).toEqual([2])
    expect(rows.filter(row => matchesView(row, { listId: 'review', status: 'error' }))).toEqual([])
  })

  it('distinguishes source labels from positions without reassigning duplicate labels or UIDs', () => {
    const rows = buildDetailRows([
      reference(2, { entry_number: 4, extraction_provenance: { entry_number: 2 } }),
      reference('missing', { index: 1, entry_number: null }),
      reference('duplicate', { entry_number: '2' }),
    ])
    expect(rows.map(row => [row.id, row.label.sourceNumber, row.label.entry, row.label.grid])).toEqual([
      ['uid:r2', 2, '[2]', '[2]'],
      ['uid:rmissing', null, '[2]', '[2]'],
      ['uid:rduplicate', '2', '[2]', '[2]'],
    ])
    expect(rows[1].label.fallbackHint).toBe('List position, not a citation number')
    expect(rows[0].label.fallbackHint).toBeUndefined()
  })

  it('only highlights markers actually present in a citing passage, never a row position', () => {
    const [unnumbered, numbered] = buildDetailRows([
      reference(1, { entry_number: null }), reference(2),
    ])
    const sentence = 'Example et al. and related work [1], [2] establish the method.'
    expect(contextMarker(unnumbered, { sentence })).toBe('')
    expect(contextMarker(unnumbered, { sentence, marker: 'Example et al.' })).toBe('Example et al.')
    expect(contextMarker(numbered, { sentence })).toBe('[2]')
    expect(contextMarker(numbered, { sentence, marker: '[99]' })).toBe('')
  })

  it('expands a selected reference even inside a previously collapsed verified run', () => {
    const rows = buildDetailRows(Array.from({ length: 15 }, (_, i) => reference(i + 1)))
    expect(paperItems(rows).filter(item => item.type === 'gap').map(item => item.rows.length)).toEqual([13])
    const selected = rows[7]
    const withSelection = paperItems(rows, { selectedId: selected.id })
    expect(withSelection.filter(item => item.type === 'entry').map(item => item.row.label.sourceNumber)).toEqual([1, 7, 8, 9, 15])
    expect(paperItems(rows, { expandAll: true }).map(item => item.row.label.sourceNumber)).toEqual(rows.map(row => row.label.sourceNumber))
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

// V7: a pure author deviation with a clear verified list offers that list.
describe('verifiedAuthorsOffer', () => {
  const authorIssue = {
    error_type: 'author',
    error_details: 'Author list differences. Missing from citation: Miloš Košprdić; Adela Ljajić.',
    cited_value: 'Baaragin, Bojana; Medvecki, Darija; Cassano, Lorenzo',
    actual_value: 'Miloš Košprdić; Adela Ljajić; Bojana Bašaragin; Darija Medvecki; Lorenzo Cassano; Nikola Milošević',
  }
  const rowOf = fields => buildDetailRows([reference(1, { status: 'error', errors: [authorIssue], ...fields })])[0]

  it('returns the verified author list for an author-only finding', () => {
    expect(verifiedAuthorsOffer(rowOf())).toEqual([
      'Miloš Košprdić', 'Adela Ljajić', 'Bojana Bašaragin', 'Darija Medvecki', 'Lorenzo Cassano', 'Nikola Milošević',
    ])
  })

  it('requires an explicitly delimited or structured author list', () => {
    const offer = fields => verifiedAuthorsOffer(rowOf({ errors: [{ ...authorIssue, ...fields }] }))
    expect(offer({ actual_value: 'Alice Smith, Bob Jones' })).toBeNull()
    expect(offer({ actual_value: ['Alice Smith'] })).toEqual(['Alice Smith'])
    expect(offer({ actual_value: 'Alice Smith', author_list_diff: { actual_authors: ['Alice Smith'] } })).toEqual(['Alice Smith'])
  })

  it('does not offer an unverified author list even if it is structured', () => {
    expect(verifiedAuthorsOffer(rowOf({ errors: [{
      ...authorIssue,
      metadata_classification: 'author_list_unverified',
      author_list_diff: { actual_authors: ['Synthetic Research Institute', 'Alice Smith'] },
    }] }))).toBeNull()
  })

  it('offers nothing when other fields also differ, the list is truncated or the work identity is open', () => {
    expect(verifiedAuthorsOffer(rowOf({ warnings: [{ warning_type: 'year', warning_details: 'Year differs' }] }))).toBeNull()
    expect(verifiedAuthorsOffer(rowOf({ errors: [{ ...authorIssue, actual_value: 'Miloš Košprdić; et al.' }] }))).toBeNull()
    expect(verifiedAuthorsOffer(rowOf({ errors: [{ ...authorIssue, actual_value: '' }] }))).toBeNull()
    expect(verifiedAuthorsOffer(rowOf({ candidate_identity_assessment: { status: 'same_work_identifier_conflict' } }))).toBeNull()
    expect(verifiedAuthorsOffer(rowOf({ errors: [{ ...authorIssue, actual_value: authorIssue.cited_value }] }))).toBeNull()
    expect(verifiedAuthorsOffer(buildDetailRows([reference(2)])[0])).toBeNull()
  })
})

describe('startPhaseText', () => {
  it('returns null for empty and generic start messages', () => {
    for (const message of [undefined, null, '', '   ', 'Check started: Initializing...', 'Starting check...', 'Reconnected to in-progress check']) {
      expect(startPhaseText(message)).toBeNull()
    }
  })

  it('trims whitespace and turns a trailing "..." into one ellipsis', () => {
    expect(startPhaseText('  Extracting text from file...  ')).toBe('Extracting text from file…')
    expect(startPhaseText('Extracting references via LLM (chunk 2/5)...')).toBe('Extracting references via LLM (chunk 2/5)…')
  })

  it('keeps messages that already end in an ellipsis or without one', () => {
    expect(startPhaseText('Fetching example.org/paper.pdf…')).toBe('Fetching example.org/paper.pdf…')
    expect(startPhaseText('Found bibliography section. Parsing references')).toBe('Found bibliography section. Parsing references')
  })
})

describe('user verdict after Keep original', () => {
  const judged = verdict => reference(3, {
    status: verdict, errors: [], warnings: [], suggestions: [],
    user_verdict: { status: verdict, original: { status: 'error', errors: [{ error_type: 'year', error_details: 'Cited 2019, published 2020.' }] } },
  })

  it('counts the verdict as the row status', () => {
    expect(countStatuses(buildDetailRows([judged('verified'), judged('unverified'), reference(5, { ...warning })])))
      .toMatchObject({ verified: 1, unverified: 1, warning: 1, error: 0 })
  })

  it('names the decision and keeps the checker finding visible', () => {
    const [verified, unverified] = buildDetailRows([judged('verified'), judged('unverified')])
    expect(bannerFor(verified)).toEqual({ strong: 'Verified by you.', text: ' Checker result: Error — Year doesn’t match the published record. Cited 2019, published 2020.' })
    expect(bannerFor(unverified).strong).toBe('Marked unverified by you.')
    expect(bannerFor(unverified).text).toBe(' Checker result: Error — Year doesn’t match the published record. Cited 2019, published 2020.')
  })

  it('leaves rows without a verdict unchanged', () => {
    const [row] = buildDetailRows([reference(6, { status: 'unverified' })])
    expect(bannerFor(row)).toEqual({ strong: 'Could not verify.', text: ' The paper was not found in any of the searched databases.' })
  })
})
