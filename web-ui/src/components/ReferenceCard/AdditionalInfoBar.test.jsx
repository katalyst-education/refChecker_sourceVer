import { render, screen, fireEvent } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '../../stores/useAuthStore'

// Mock the API and Tauri bridge so the bar renders in isolation.
const removeSeenReference = vi.hoisted(() => vi.fn(() => Promise.resolve({})))
vi.mock('../../utils/api', () => ({ removeSeenReference }))
vi.mock('../../utils/tauriBridge', () => ({ openExternal: vi.fn(), isTauri: () => false }))
vi.mock('../MainPanel/ArticleAssistant', () => ({ default: () => <button type="button">Chat with article</button> }))

import AdditionalInfoBar from './AdditionalInfoBar'

beforeEach(() => useAuthStore.setState({ isLoading: false, localModeConfirmed: true }))
afterEach(() => useAuthStore.setState(useAuthStore.getInitialState()))

describe('AdditionalInfoBar real-data gating', () => {
  it('keeps chat but does not offer shared library removal to a non-admin', () => {
    useAuthStore.setState({ authRequired: true, localModeConfirmed: false, user: { id: 18, is_admin: false } })
    render(<AdditionalInfoBar reference={{ title: 'Synthetic reference' }} chatCheckId={42} />)
    expect(screen.getByRole('button', { name: 'Chat with article' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove from library' })).not.toBeInTheDocument()
  })

  it('places the yellow comparison pill and warning icon immediately before Remove from library', () => {
    const citation = { title: 'Paper', venue: 'Journal' }
    const reference = { ...citation, warnings: [{
      warning_type: 'cache_inconsistency', cached_identity: 'earlier',
      current_citation: citation, previous_citation: { ...citation, venue: 'Another journal' },
    }] }
    render(<AdditionalInfoBar reference={reference} checkId={42} index={0} />)
    const compare = screen.getByRole('button', { name: 'Compare citations' })
    const remove = screen.getByRole('button', { name: 'Remove from library' })
    expect(compare.nextElementSibling).toBe(remove)
    expect(compare.style.color).toBe('var(--sv-tag-yellow)')
    expect(compare.style.borderRadius).toBe(remove.style.borderRadius)
    expect(compare.style.padding).toBe(remove.style.padding)
    expect(compare.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.queryByRole('table')).toBeNull()
    fireEvent.click(compare)
    expect(compare).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('table', { name: 'Citation versions' })).toBeInTheDocument()
    expect(screen.getByText('1 field differs')).toBeInTheDocument()
    fireEvent.click(compare)
    expect(screen.queryByRole('table')).toBeNull()
  })
  it('renders nothing when there is no enrichment signal and nothing cacheable', () => {
    const { container } = render(<AdditionalInfoBar reference={{}} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('shows the Abstract pill only when enrichment.abstract exists', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { abstract: 'An abstract.' } }} />)
    expect(screen.getByRole('button', { name: 'Abstract' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Claim' })).toBeNull()
    expect(screen.queryByText('Preprint')).toBeNull()
  })

  it('shows the Claim pill only when enrichment.tldr exists', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { tldr: 'One line.' } }} />)
    expect(screen.getByRole('button', { name: 'Claim' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Abstract' })).toBeNull()
  })

  it('shows the Preprint pill only when enrichment.is_preprint is set', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { is_preprint: true } }} />)
    expect(screen.getByText('Preprint')).toBeInTheDocument()
  })

  it('renders the Full-text link when an open-access pdf url exists', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { oa_pdf_url: 'https://ex.com/p.pdf' } }} />)
    const link = screen.getByRole('link', { name: /View full text/ })
    expect(link).toHaveAttribute('href', 'https://ex.com/p.pdf')
  })

  it('offers only the library removal action for a reference with a title', () => {
    render(<AdditionalInfoBar reference={{ title: 'A real paper' }} />)
    expect(screen.getByRole('button', { name: 'Remove from library' })).toBeInTheDocument()
    expect(screen.queryByText(/in library/i)).toBeNull()
    // No enrichment -> none of the info pills appear.
    expect(screen.queryByRole('button', { name: 'Abstract' })).toBeNull()
    expect(screen.queryByText(/^Published /)).toBeNull()
    expect(screen.queryByText(/^Topics:/)).toBeNull()
  })

  it('no longer renders a "Published …" pill (the date is rendered by ReferenceEnrichmentStrip, not here)', () => {
    // AdditionalInfoBar deliberately does NOT render the publication date: the
    // real full date (e.g. "Oct 1, 2021") is rendered as plain "Published:"
    // text in Row-1 of ReferenceEnrichmentStrip (see R01/K2). Keeping it out of
    // this bar avoids a duplicate, looks-clickable-but-inert "Published" pill.
    for (const publication_date of ['Oct 1, 2021', '2021', '2021-10-01']) {
      const { unmount } = render(<AdditionalInfoBar reference={{ enrichment: { publication_date } }} />)
      expect(screen.queryByText(/^Published /)).toBeNull()
      unmount()
    }
  })

  it('abstains from the Published badge when publication_date has no real content', () => {
    // Empty / non-date strings carry no real signal -> badge omitted, never faked.
    const { rerender } = render(<AdditionalInfoBar reference={{ enrichment: { publication_date: '' } }} />)
    expect(screen.queryByText(/^Published /)).toBeNull()
    rerender(<AdditionalInfoBar reference={{ enrichment: { publication_date: 'n/a' } }} />)
    expect(screen.queryByText(/^Published /)).toBeNull()
  })

  it('omits the Published badge when there is no publication_date', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { abstract: 'x' } }} />)
    expect(screen.queryByText(/^Published /)).toBeNull()
  })

  it('shows the Topics badge listing fields_of_study only when present', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { fields_of_study: ['Computer Science', 'Machine Learning'] } }} />)
    expect(screen.getByText(/^Topics: Computer Science, Machine Learning/)).toBeInTheDocument()
  })

  it('omits the Topics badge when fields_of_study is empty or absent', () => {
    const { rerender } = render(<AdditionalInfoBar reference={{ enrichment: { fields_of_study: [] } }} />)
    expect(screen.queryByText(/^Topics:/)).toBeNull()
    rerender(<AdditionalInfoBar reference={{ enrichment: { abstract: 'x' } }} />)
    expect(screen.queryByText(/^Topics:/)).toBeNull()
  })

  it('shows a Checking… status pill only while the reference is checking', () => {
    render(<AdditionalInfoBar reference={{ status: 'checking' }} />)
    expect(screen.getByText('Checking…')).toBeInTheDocument()
  })

  it('shows a Pending status pill only while the reference is pending', () => {
    render(<AdditionalInfoBar reference={{ status: 'pending' }} />)
    expect(screen.getByText('Pending')).toBeInTheDocument()
  })

  it('omits the status pill for non-pending/checking statuses', () => {
    render(<AdditionalInfoBar reference={{ status: 'verified', enrichment: { abstract: 'x' } }} />)
    expect(screen.queryByText('Checking…')).toBeNull()
    expect(screen.queryByText('Pending')).toBeNull()
  })

  it('R33: every pill uses the shared 8px control radius (the ONE radius decision), never 9999px', () => {
    // The Pill is the most-seen pill in the app; BUTTON_DESIGN §1.0/§4.7 makes it
    // 8px (--control-radius) so it reads as part of the action-control family.
    render(<AdditionalInfoBar reference={{ enrichment: { abstract: 'An abstract.', tldr: 'A claim.', is_preprint: true } }} />)
    const pills = [
      screen.getByRole('button', { name: 'Abstract' }),
      screen.getByRole('button', { name: 'Claim' }),
      screen.getByText('Preprint'),
    ]
    for (const pill of pills) {
      expect(pill.style.borderRadius).toBe('var(--control-radius)')
      expect(pill.style.borderRadius).not.toBe('9999px')
    }
  })

  it('R44: the in-library remove is clearly "Remove from library" and calls the library handler (not the list/check remove)', async () => {
    render(<AdditionalInfoBar reference={{ title: 'A real paper' }} />)
    // Clear, distinct label so it is never confused with the reference-list
    // "Remove" (which removes the ref from the check, a different handler).
    const removeBtn = screen.getByRole('button', { name: 'Remove from library' })
    expect(removeBtn).toBeInTheDocument()
    fireEvent.click(removeBtn)
    expect(removeSeenReference).toHaveBeenCalledTimes(1)
    await screen.findByText('Removed')
  })

  it('Funding: shows a clickable Funding button only when funders exist, and toggles a panel listing them', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { funders: ['National Institutes of Health', 'Wellcome Trust'] } }} />)
    const fundBtn = screen.getByRole('button', { name: 'Funding' })
    expect(fundBtn).toBeInTheDocument()
    // Panel is closed until clicked (like Abstract / Claim).
    expect(screen.queryByText('National Institutes of Health')).toBeNull()
    fireEvent.click(fundBtn)
    expect(screen.getByText('National Institutes of Health')).toBeInTheDocument()
    expect(screen.getByText('Wellcome Trust')).toBeInTheDocument()
  })

  it('omits the Funding button when there are no funders (real-data-gated)', () => {
    render(<AdditionalInfoBar reference={{ enrichment: { abstract: 'x' } }} />)
    expect(screen.queryByRole('button', { name: 'Funding' })).toBeNull()
  })
})
