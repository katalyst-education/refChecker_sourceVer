import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ReferenceCard from './ReferenceCard'
import ErrorDetails from './ErrorDetails'

vi.mock('../../stores/useStyleStore', () => ({
  useStyleStore: selector => selector({ format: 'ieee', styleOptions: {} }),
}))
vi.mock('../../stores/useHistoryStore', () => ({
  useHistoryStore: selector => selector({ selectedCheckId: 27 }),
}))
vi.mock('../../utils/tauriBridge', () => ({ openExternal: vi.fn(), isTauri: () => false }))
vi.mock('./AdditionalInfoBar', () => ({ default: () => null }))
vi.mock('./ReferenceEnrichmentStrip', () => ({ default: () => null }))
vi.mock('../MainPanel/ArticleAssistant', () => ({ default: () => null }))

afterEach(cleanup)
const corporate = 'IBULU and IEA-PVPS'
const people = ['Sjipjifii Wufpacl', 'Ajhfaet Wiwa', 'G. Hiatz']
const base = { title: 'End-of-life management: Segoh psomobojrook panels',
  authors: [corporate], year: 2016, errors: [], warnings: [], suggestions: [] }

function issueFor(type, values) {
  return { [`${type}_type`]: 'author', [`${type}_details`]: 'Author list differences.',
    metadata_classification: 'author_list_mismatch', correction_supported: false, ...values }
}
function renderIssue(type, values) {
  return render(<ReferenceCard reference={{ ...base, status: type,
    [type === 'error' ? 'errors' : 'warnings']: [issueFor(type, values)] }} index={2} isCheckComplete />)
}

describe('ReferenceCard cited and actual finding values', () => {
  it.each(['error', 'warning'])('shows the complete corporate and personal arrays for an author %s', type => {
    const { container } = renderIssue(type, { cited_value: [corporate], actual_value: people })
    expect(screen.getByText(people.join('; '))).toBeInTheDocument()
    const citedRow = [...container.querySelectorAll('div.flex.ml-6')]
      .find(row => row.textContent.startsWith('cited:'))
    expect(citedRow).toHaveTextContent(corporate)
    expect(citedRow.querySelector('a')).toBeNull()
    expect(container).not.toHaveTextContent('I. A. IEA-PVPS')
    expect(container).not.toHaveTextContent('[object Object]')
  })

  it.each(['error', 'warning'])('renders structured author objects and preserves surname commas for a %s', type => {
    renderIssue(type, { cited_value: [{ literal: corporate }], actual_value: [
      { name: 'Wufpacl, Sjipjifii' }, { given: 'Ajhfaet', family: 'Wiwa' },
      { givenName: 'G.', familyName: 'Hiatz' },
    ] })
    expect(screen.getByText('Wufpacl, Sjipjifii; Ajhfaet Wiwa; G. Hiatz')).toBeInTheDocument()
  })

  it.each(['error', 'warning'])('uses complete author-list evidence when a %s lacks direct values', type => {
    renderIssue(type, { author_list_diff: { cited_authors: [corporate], actual_authors: people } })
    expect(screen.getByText(people.join('; '))).toBeInTheDocument()
  })

  it.each(['error', 'warning'])('omits empty comparison rows for a %s', type => {
    const { container } = renderIssue(type, { cited_value: [null, '', {}], actual_value: [] })
    expect(container.querySelectorAll('div.flex.ml-6')).toHaveLength(0)
    expect(screen.queryByText(/^cited:?$/)).toBeNull()
    expect(screen.queryByText(/^actual:?$/)).toBeNull()
  })

  it('keeps a scalar zero value visible', () => {
    renderIssue('error', { cited_value: 0, actual_value: 12 })
    expect(screen.getByText('0')).toBeInTheDocument()
    expect(screen.getByText('12')).toBeInTheDocument()
  })
})

describe('ErrorDetails uses the same structured comparison display', () => {
  it.each(['error', 'warning'])('renders full lists and warning/error details for %s', type => {
    render(<ErrorDetails title="Finding" type={type} items={[issueFor(type, {
      cited_value: [{ literal: corporate }], actual_value: [
        { name: 'Wufpacl, Sjipjifii' }, { givenName: 'Ajhfaet', familyName: 'Wiwa' }, { name: 'G. Hiatz' },
      ],
    })]} />)
    expect(screen.getByText(corporate)).toBeInTheDocument()
    expect(screen.getByText('Wufpacl, Sjipjifii; Ajhfaet Wiwa; G. Hiatz')).toBeInTheDocument()
    expect(screen.getByText('author: Author list differences.')).toBeInTheDocument()
  })

  it('omits empty and absent values', () => {
    render(<ErrorDetails title="Finding" type="error" items={[
      issueFor('error', {}), issueFor('error', { cited_value: [], actual_value: {} }),
    ]} />)
    expect(screen.queryByText('cited:')).toBeNull()
    expect(screen.queryByText('actual:')).toBeNull()
  })
})
