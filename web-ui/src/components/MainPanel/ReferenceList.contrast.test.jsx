import { render } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import ReferenceList from './ReferenceList'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useReferenceSearchStore } from '../../stores/useReferenceSearchStore'
import { contrast, THEMES } from '../../test/themeContrast'

vi.mock('../../utils/api', () => ({
  addReferenceToCheck: vi.fn(),
  removeReferenceFromCheck: vi.fn(),
  moveReferenceReviewList: vi.fn(),
  suggestAlternativeReference: vi.fn(),
  startReferenceSearch: vi.fn(),
  startReferenceVerification: vi.fn(),
  cancelReferenceSearch: vi.fn(),
  beginAuthenticatedSourceSession: vi.fn(),
  completeAuthenticatedSourceSession: vi.fn(),
  resolveDoi: vi.fn(),
  getReferenceInvestigations: vi.fn(() => Promise.resolve({ data: { investigations: [] } })),
  investigateReferenceSuggestion: vi.fn(),
  removeSeenReference: vi.fn(),
  fetchAuthorProfile: vi.fn(),
  findAuthorProfile: vi.fn(),
  getVenueProfile: vi.fn(),
}))
vi.mock('../../utils/logger', () => ({ logger: { info: vi.fn(), warn: vi.fn(), warning: vi.fn(), error: vi.fn(), debug: vi.fn() } }))

// One reference per finding kind the classic list draws, with the enrichment a
// real Crossref/OpenAlex/Semantic Scholar match carries (QA check #7, B27).
const base = { authors: ['Ada Example', 'Bob Writer'], year: 2024, venue: 'Journal of Examples', doi: '10.1000/x1',
  citation_contexts: [{ sentence: 'As shown in [1].', marker: '[1]' }] }
const enrichment = {
  publication_type: 'journal-article', cited_by_count: 403, reference_count: 85, openalex_id: 'W1',
  biblio: { volume: '650', issue: '8103', first_page: '857', last_page: '863' },
  has_funding: true, funders: ['Example Foundation'], fields_of_study: ['Biology'], is_open_access: true,
  abstract: 'An abstract.', tldr: 'A claim.', is_preprint: true, oa_pdf_url: 'https://example.org/p.pdf',
}
const references = [
  { ...base, index: 0, ref_uid: 'verified', title: 'Verified paper', status: 'verified', enrichment,
    verified_url: 'https://doi.org/10.1000/x1', matched_database: 'CrossRef',
    infos: [{ info_details: 'Sources disagree on the year', source_years: [{ source: 'CrossRef', year: 2024 }] }] },
  { ...base, index: 1, ref_uid: 'warning', title: 'Warning paper', status: 'warning',
    warnings: [{ error_type: 'venue', error_details: 'Venue differs', ref_venue_correct: 'Proc. X' }],
    extraction_provenance: { source_text: '[2] Warning paper', entry_number: 2, review: { venue: 'unclear' } } },
  { ...base, index: 2, ref_uid: 'error', title: 'Error paper', status: 'error',
    errors: [{ error_type: 'year', error_details: 'Year mismatch', ref_year_correct: 2025 }], corrected_reference: { year: 2025 } },
  { ...base, index: 3, ref_uid: 'suggestion', title: 'Suggestion paper', status: 'suggestion',
    suggestions: [{ suggestion_type: 'doi', suggestion_details: 'Add the DOI' }] },
  { ...base, index: 4, ref_uid: 'unverified', title: 'Unverified paper', status: 'unverified',
    errors: [{ error_type: 'unverified', error_details: 'Could not find' }] },
]

const transparent = (value) => !value || value === 'transparent' || value === 'none' || /^rgba\(0, 0, 0, 0\)$/.test(value)
const definedIn = (theme, value) => {
  const name = String(value).match(/^var\(\s*(--[\w-]+)\s*(?:,.*)?\)$/)
  return !name || name[1] in THEMES[theme] || /,/.test(value)
}
// Colour and fill as the browser cascades them from inline styles: an
// undefined custom property makes the declaration inherit.
const colorOf = (theme, element) => {
  for (let node = element; node && node !== document.body; node = node.parentElement) {
    const color = node.style.color
    if (color && color !== 'currentcolor' && definedIn(theme, color)) return color
  }
  return 'var(--color-text-primary)'
}
const surfaceOf = (element) => {
  for (let node = element; node && node !== document.body; node = node.parentElement) {
    const fill = node.style.backgroundColor || node.style.background
    if (!transparent(fill)) return fill
  }
  return 'var(--color-bg-primary)'
}
const ownText = (element) => [...element.childNodes]
  .filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join('').trim()

beforeEach(() => {
  useHistoryStore.setState({
    selectedCheckId: 7, selectedCheck: { id: 7, status: 'completed', results: references }, history: [], detailCache: {},
  })
  useCheckStore.setState({ currentCheckId: null, statusFilter: [] })
  useReferenceSearchStore.setState({ operations: {} })
})

// B27: the "Classic reference list" (More views) drew finding texts, chips and
// the Remove action in the bright legacy status colours (serious axe findings).
describe('Classic reference list text contrast', () => {
  it.each(['light', 'dark'])('keeps every text readable on its surface in %s', theme => {
    const { container } = render(<ReferenceList references={references} isCheckComplete referenceLists={[]} />)

    const texts = [...container.querySelectorAll('*')].filter(element => ownText(element))
    expect(texts.length).toBeGreaterThan(60)
    const failures = []
    for (const element of texts) {
      const foreground = colorOf(theme, element)
      const background = surfaceOf(element)
      const ratio = contrast(theme, foreground, background)
      if (ratio < 4.5) failures.push(`${ratio.toFixed(2)} ${foreground} on ${background}: ${ownText(element).slice(0, 40)}`)
    }
    expect([...new Set(failures)]).toEqual([])
  })
})
