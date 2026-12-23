import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DatabaseAvailabilityHeader, DatabaseCoverageNotice } from './DatabaseAvailability'
import { useSettingsStore } from '../../stores/useSettingsStore'

const mock = vi.hoisted(() => ({ health: {} }))
vi.mock('../../hooks/useDatabaseHealth', () => ({ useDatabaseHealth: () => mock.health }))

const healthy = { provider: 'crossref', label: 'CrossRef', status: 'ok', enabled: true, detail: 'Expected test reference found.' }
const local = { provider: 'local_dblp', label: 'DBLP snapshot', kind: 'local', status: 'ok', enabled: true }
const limited = { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'rate_limited', enabled: true, detail: 'Provider requested a cooldown.', retry_after_seconds: 60 }

const openDrawer = (name = /^Databases · /) => {
  fireEvent.click(screen.getByRole('button', { name }))
  return screen.getByRole('dialog', { name: 'Database availability' })
}

beforeEach(() => {
  mock.health = { providers: [healthy, limited], checkedAt: Date.now(), now: Date.now(), loading: false, error: null, refresh: vi.fn() }
})

describe('database availability trigger and drawer', () => {
  it('summarises issues in the header trigger on every page', () => {
    render(<DatabaseAvailabilityHeader />)
    const trigger = screen.getByRole('button', { name: 'Databases · 1 issue' })
        expect(trigger).toHaveAttribute('aria-expanded', 'false')
  })

  it('lists problem rows first, then available databases, and checks again on request', () => {
    mock.health.providers = [healthy, local, limited]
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer()
    expect(within(drawer).getByText('2 of 3 active sources available')).toBeVisible()
    expect(within(drawer).getByText(/availability probes, not the sources used to check your references/i)).toBeVisible()
    expect(within(drawer).getByText(/Verification can continue/)).toBeVisible()
    const rows = within(within(drawer).getByRole('list', { name: 'Databases' })).getAllByRole('listitem')
    expect(rows.map(row => row.textContent)).toEqual([
      'Semantic ScholarProvider requested a cooldown. Retry available in 60 seconds.Rate limited',
      'CrossRefAvailable',
      'DBLP snapshotLocalAvailable',
    ])
    fireEvent.click(within(drawer).getByRole('button', { name: 'Check again' }))
    expect(mock.health.refresh).toHaveBeenCalledWith({ force: true })
  })

  it.each([
    ['while checking', { loading: true }, 'Checking databases…'],
    ['after a failed refresh', { error: 'Availability check failed.' }, 'Availability refresh failed'],
    ['before any active source was probed', { providers: [] }, 'Availability unchecked'],
    ['for an expired observation', { checkedAt: Date.now() - 25 * 60 * 60 * 1000 }, 'Availability observation expired'],
  ])('explains the availability count only next to a count, not %s', (_name, state, summary) => {
    Object.assign(mock.health, state)
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer(/^Databases/)
    expect(within(drawer).getByRole('status')).toHaveTextContent(summary)
    expect(within(drawer).queryByText(/availability probes, not the sources used to check your references/i)).not.toBeInTheDocument()
  })

  it('keeps test-reference misses inconclusive and optional unconfigured sources separate', () => {
    mock.health.providers = [healthy, { provider: 'dblp', label: 'DBLP', status: 'no_match', enabled: true }, { provider: 'paperclip', label: 'Paperclip', status: 'unconfigured', enabled: false }]
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer()
    expect(within(drawer).getByText('1 of 2 active sources available')).toBeVisible()
    expect(within(drawer).getAllByText('Inconclusive').length).toBeGreaterThan(0)
    expect(within(drawer).queryByText('Unreachable')).not.toBeInTheDocument()
    expect(within(drawer).getByText('1 optional source disabled or unconfigured')).toBeVisible()
  })

  it('keeps a same-day observation current and labels a stale one', () => {
    mock.health.checkedAt = Date.now() - 23 * 60 * 60 * 1000
    const { unmount } = render(<DatabaseAvailabilityHeader />)
    expect(within(openDrawer()).queryByText('Availability observation expired')).toBeNull()
    unmount()
    mock.health.checkedAt = Date.now() - 25 * 60 * 60 * 1000
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer('Databases · Stale')
    expect(within(drawer).getByText('Availability observation expired')).toBeVisible()
    expect(within(drawer).getByText(/previous results appear below/)).toBeVisible()
  })

  it('explains response and snapshot failures alongside connection failures', () => {
    mock.health.providers = [
      { provider: 'crossref', label: 'CrossRef', status: 'failed', reason: 'invalid_response', enabled: true },
      { provider: 'local_dblp', label: 'DBLP snapshot', kind: 'local', status: 'failed', reason: 'missing_file', enabled: true },
      { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'failed', reason: 'connection', enabled: true },
    ]
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer()
    expect(within(drawer).getByText('0 of 3 active sources available')).toBeVisible()
    expect(within(drawer).getAllByText('Invalid response').length).toBeGreaterThan(0)
    expect(within(drawer).getAllByText('Missing snapshot').length).toBeGreaterThan(0)
    expect(within(drawer).getAllByText('Unreachable').length).toBeGreaterThan(0)
  })

  it('offers the API keys settings for a credentials problem', () => {
    const openSettings = vi.fn()
    useSettingsStore.setState({ openSettings })
    mock.health.providers = [healthy, { provider: 'springer', label: 'Springer Nature', status: 'credentials', enabled: true }]
    render(<DatabaseAvailabilityHeader />)
    fireEvent.click(within(openDrawer()).getByRole('button', { name: 'Open API Keys' }))
    expect(openSettings).toHaveBeenCalledWith('API Keys')
  })

  it('focuses close, closes with Escape or the scrim, and restores trigger focus', () => {
    const { container } = render(<DatabaseAvailabilityHeader />)
    const trigger = screen.getByRole('button', { name: 'Databases · 1 issue' })
    const drawer = openDrawer()
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    expect(within(drawer).getByRole('button', { name: 'Close database availability' })).toHaveFocus()
    fireEvent.keyDown(drawer, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
    openDrawer()
    fireEvent.click(container.querySelector('.sv-db__scrim'))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('shows a refresh failure without blocking verification', () => {
    mock.health = { ...mock.health, providers: [], error: 'Database availability could not be checked. Verification can continue.' }
    render(<DatabaseAvailabilityHeader />)
    const drawer = openDrawer('Databases · Check failed')
    expect(within(drawer).getByText('Availability refresh failed')).toBeVisible()
    expect(within(drawer).getByText(/could not be checked/)).toBeVisible()
  })

  it('keeps saved-run coverage independent from the current availability observation', () => {
    render(<DatabaseCoverageNotice snapshot={[limited]} />)
    fireEvent.click(screen.getByText('Database availability needed attention during this check'))
    expect(screen.getByText(/Semantic Scholar: Rate limited/)).toBeVisible()
    expect(screen.getByText(/not a record of the lookups made for this check/i)).toBeVisible()
    mock.health.providers = [healthy]
    expect(screen.getByText(/Semantic Scholar: Rate limited/)).toBeVisible()
  })
})
