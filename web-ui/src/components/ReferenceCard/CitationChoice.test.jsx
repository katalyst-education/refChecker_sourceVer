import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CitationChoice from './CitationChoice'
import { decideReferenceWarning, getCitationComparisons } from '../../utils/api'
import { useHistoryStore } from '../../stores/useHistoryStore'

vi.mock('../../utils/api', () => ({ decideReferenceWarning: vi.fn(), getCitationComparisons: vi.fn() }))

const current = { title: 'Paper', authors: ['A. Author'], venue: 'Journal', year: '2020' }
const previous = { ...current, venue: 'Journal, vol &#x20;' }
const warning = { warning_type: 'cache_inconsistency', cached_identity: 'previous', current_citation: current, previous_citation: previous }
const reference = { ...current, ref_uid: 'row-1', warnings: [warning], status: 'warning' }

beforeEach(() => {
  vi.clearAllMocks()
  useHistoryStore.setState({ selectedCheck: { id: 42, results: [reference] }, history: [], detailCache: {} })
  decideReferenceWarning.mockResolvedValue({ data: { reference: { ...reference, status: 'verified', warnings: [] } } })
})

describe('CitationChoice', () => {
  it.each([
    ['current', 'Use current citation'],
    ['previous', 'Use earlier citation'],
    ['both', 'Both citations are valid'],
  ])('saves %s and updates the visible history', async (decision, label) => {
    render(<CitationChoice reference={reference} warning={warning} checkId={42} index={0} />)
    expect(screen.getByRole('table', { name: 'Citation versions' })).toBeTruthy()
    expect(screen.getByText('Journal, vol')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: label }))
    await waitFor(() => expect(decideReferenceWarning).toHaveBeenCalledWith(42, 'uid:row-1', expect.objectContaining({ decision, cached_identity: 'previous' })))
    await waitFor(() => expect(useHistoryStore.getState().selectedCheck.results[0].warnings).toEqual([]))
  })

  it('loads citations for an existing warning and keeps retry controls after failure', async () => {
    getCitationComparisons.mockResolvedValue({ data: [warning] })
    decideReferenceWarning.mockRejectedValue(new Error('offline'))
    render(<CitationChoice reference={reference} warning={{ warning_type: 'cache_inconsistency', cached_identity: 'previous' }} checkId={42} index={0} />)
    await screen.findByRole('table')
    fireEvent.click(screen.getByRole('button', { name: 'Both citations are valid' }))
    await screen.findByRole('alert')
    expect(screen.getByRole('button', { name: 'Both citations are valid' }).disabled).toBe(false)
    expect(useHistoryStore.getState().selectedCheck.results[0].warnings).toHaveLength(1)
  })

  it('marks changed fields and highlights the differing text', () => {
    const { container } = render(<CitationChoice reference={reference} warning={warning} checkId={42} index={0} />)
    expect(screen.getByText('1 field differs')).toBeTruthy()
    expect(screen.getByText('Different')).toBeTruthy()
    const changed = container.querySelectorAll('tr.citation-choice-different')
    expect(changed).toHaveLength(1)
    expect(changed[0].textContent).toContain('Venue')
    expect(changed[0].querySelector('mark').textContent).toContain('Journal')
    expect(container.querySelector('tr:not(.citation-choice-different) mark')).toBeNull()
  })
})
