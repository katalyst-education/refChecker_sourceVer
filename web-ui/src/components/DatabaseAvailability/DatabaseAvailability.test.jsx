import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DatabaseAvailabilityHeader, DatabaseAvailabilityIndicator, DatabaseAvailabilityPanel, DatabaseCoverageNotice } from './DatabaseAvailability'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useCheckStore } from '../../stores/useCheckStore'

const mock = vi.hoisted(() => ({ health: {} }))
vi.mock('../../hooks/useDatabaseHealth', () => ({ useDatabaseHealth: () => mock.health }))

const healthy = { provider: 'crossref', label: 'CrossRef', status: 'ok', enabled: true, detail: 'Expected test reference found.' }
const limited = { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'rate_limited', enabled: true, detail: 'Provider requested a cooldown.', retry_after_seconds: 60 }

beforeEach(() => {
  mock.health = { providers: [healthy, limited], checkedAt: Date.now(), now: Date.now(), loading: false, error: null, refresh: vi.fn() }
  useHistoryStore.setState({ selectedCheckId: -1, selectedCheck: null })
  useCheckStore.setState({ currentCheckId: null })
})

describe('database availability views', () => {
  it('shows affected providers beside new-check input and reveals all providers on request', () => {
    render(<DatabaseAvailabilityPanel />)
    expect(screen.getByText('1 of 2 available')).toBeVisible()
    expect(screen.getByText('Semantic Scholar')).toBeVisible()
    expect(screen.queryByText('CrossRef')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Show all databases/ }))
    expect(screen.getByText('CrossRef')).toBeVisible()
    expect(screen.queryByText('Inconclusive')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Check again' }))
    expect(mock.health.refresh).toHaveBeenCalledWith({ force: true })
  })

  it('keeps test-reference misses inconclusive and optional unconfigured sources separate', () => {
    mock.health.providers = [healthy, { provider: 'dblp', label: 'DBLP', status: 'no_match', enabled: true }, { provider: 'paperclip', label: 'Paperclip', status: 'unconfigured', enabled: false }]
    render(<DatabaseAvailabilityPanel />)
    expect(screen.getByText('1 of 2 available')).toBeVisible()
    expect(screen.getByText('Inconclusive', { selector: 'span' })).toBeVisible()
    expect(screen.queryByText('Unreachable')).not.toBeInTheDocument()
    expect(screen.getByText('1 optional source disabled or unconfigured')).toBeVisible()
  })

  it('keeps a same-day observation current', () => {
    mock.health.checkedAt = Date.now() - 23 * 60 * 60 * 1000
    render(<DatabaseAvailabilityPanel />)
    expect(screen.queryByText('Availability observation expired')).toBeNull()
  })

  it('gives a stale observation an explicit label', () => {
    mock.health.checkedAt = Date.now() - 25 * 60 * 60 * 1000
    render(<DatabaseAvailabilityPanel />)
    expect(screen.getByText('Availability observation expired')).toBeVisible()
    expect(screen.getByText(/previous results appear below/)).toBeVisible()
  })

  it('explains response and snapshot failures alongside connection failures', () => {
    mock.health.providers = [
      { provider: 'crossref', label: 'CrossRef', status: 'failed', reason: 'invalid_response', enabled: true },
      { provider: 'local_dblp', label: 'DBLP snapshot', kind: 'local', status: 'failed', reason: 'missing_file', enabled: true },
      { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'failed', reason: 'connection', enabled: true },
    ]
    render(<DatabaseAvailabilityPanel />)
    expect(screen.getByText('0 of 3 available')).toBeVisible()
    expect(screen.getByText('Invalid response', { selector: 'span' })).toBeVisible()
    expect(screen.getByText('Missing snapshot', { selector: 'span' })).toBeVisible()
    expect(screen.getByText('Unreachable', { selector: 'span' })).toBeVisible()
  })

  it('opens the compact popover, closes with Escape, and restores trigger focus', () => {
    render(<DatabaseAvailabilityIndicator />)
    const trigger = screen.getByRole('button', { name: 'Database availability: 1 issue' })
    fireEvent.click(trigger)
    expect(screen.getByRole('dialog', { name: 'Database availability' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Close database availability' })).toHaveFocus()
    expect(within(screen.getByRole('dialog')).getByText('CrossRef')).toBeVisible()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    fireEvent.click(trigger)
    fireEvent.pointerDown(document.body)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('uses the header indicator for an opened document and leaves New SourceVerify to the input panel', () => {
    const { rerender } = render(<DatabaseAvailabilityHeader />)
    expect(screen.queryByRole('button', { name: /Database availability:/ })).not.toBeInTheDocument()
    act(() => useHistoryStore.setState({ selectedCheckId: 7, selectedCheck: { id: 7, status: 'completed' } }))
    rerender(<DatabaseAvailabilityHeader />)
    expect(screen.getByRole('button', { name: /Database availability:/ })).toBeVisible()
    act(() => useHistoryStore.setState({ selectedCheckId: -1, selectedCheck: null }))
    expect(screen.queryByRole('button', { name: /Database availability:/ })).not.toBeInTheDocument()
  })

  it('keeps saved-run coverage independent from the current availability observation', () => {
    render(<DatabaseCoverageNotice snapshot={[limited]} />)
    fireEvent.click(screen.getByText('Database availability needed attention during this check'))
    expect(screen.getByText(/Semantic Scholar: Rate limited/)).toBeVisible()
    mock.health.providers = [healthy]
    expect(screen.getByText(/Semantic Scholar: Rate limited/)).toBeVisible()
  })
})
