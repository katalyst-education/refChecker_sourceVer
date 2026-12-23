import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expectHeadingOutline } from '../../test/headingOutline'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuthStore } from '../../stores/useAuthStore'
import ReferenceLibrary from './ReferenceLibrary'

const api = vi.hoisted(() => ({
  listSeenReferences: vi.fn(), removeSeenReference: vi.fn(), clearSeenReferences: vi.fn(), backfillSeenReferences: vi.fn(),
}))
vi.mock('../../utils/api', () => api)

const attention = {
  identity_key: 'doi:10.1/attention', title: 'Attention is all you need', status: 'verified', year: 2017, venue: 'NeurIPS',
  authors: '["Vaswani, A.", "Shazeer, N.", "Parmar, N.", "Uszkoreit, J."]', doi: '10.1/attention', matched_db: 'Semantic Scholar',
  times_seen: 14, last_seen_check_id: 31, last_seen_paper_title: 'ICDTE_DE5031_Bigler_chatti.docx',
}
const podcasts = {
  identity_key: 'title:podcasts', title: 'Podcasts als Lernmedium in der Lehrerbildung', status: 'unverified', year: 2020,
  authors: 'Hofer, S.', times_seen: 1, last_seen_check_id: null,
}
const page = (items, extra = {}) => ({ data: {
  total: 1284, matched: 1284, counts: { all: 1284, verified: 1231, unverified: 53 }, items,
  recent_growth: { last_24_hours: 12, last_7_days: 36 }, db_path: '/data/cache/refchecker.db', ...extra,
} })

beforeEach(() => {
  vi.resetAllMocks()
  useAuthStore.setState({ isLoading: false, localModeConfirmed: true })
  Object.assign(HTMLDialogElement.prototype, {
    showModal() { this.setAttribute('open', '') },
    close() { this.removeAttribute('open') },
  })
  api.listSeenReferences.mockResolvedValue(page([attention, podcasts]))
})

afterEach(() => {
  cleanup()
  useAuthStore.setState(useAuthStore.getInitialState())
  vi.useRealTimers()
  delete HTMLDialogElement.prototype.showModal
  delete HTMLDialogElement.prototype.close
})

const rowOf = async (title) => (await screen.findByText(title)).closest('[role="row"]')

describe('Reference library', () => {
  it('keeps the library readable without offering deletion to a signed-in non-admin', async () => {
    useAuthStore.setState({ authRequired: true, localModeConfirmed: false, user: { id: 18, is_admin: false } })
    render(<ReferenceLibrary />)

    const row = within(await rowOf('Attention is all you need'))
    expect(row.getByRole('link', { name: /at its source/ })).toBeInTheDocument()
    expect(row.queryByRole('button', { name: /from the library/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear library' })).not.toBeInTheDocument()
  })

  it('offers global deletion to a signed-in admin', async () => {
    useAuthStore.setState({ authRequired: true, localModeConfirmed: false, user: { id: 17, is_admin: true } })
    render(<ReferenceLibrary />)

    const row = within(await rowOf('Attention is all you need'))
    expect(row.getByRole('button', { name: /from the library/ })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Clear library' })).toBeInTheDocument()
  })

  it('shows Clear library as a danger button next to the page title', async () => {
    render(<ReferenceLibrary />)
    const clear = await screen.findByRole('button', { name: 'Clear library' })
    expect(clear).toHaveClass('sv-button', 'sv-button--danger')
    expect(clear.closest('.sv-page__head')).toContainElement(screen.getByRole('heading', { level: 1, name: 'Reference library' }))
  })

  it('lists references with status, source, count and the pager', async () => {
    render(<ReferenceLibrary />)
    expect(screen.getByText(/merges references it recognizes as the same work, so a work usually appears once even when several checks cite it/i)).toBeVisible()
    expect(screen.queryByText(/counts works once/i)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Reference library' })).toBeInTheDocument()
    const first = within(await rowOf('Attention is all you need'))
    expect(first.getByText('Verified')).toBeInTheDocument()
    expect(first.getByText('Vaswani, A., Shazeer, N., Parmar, N. et al. · 2017 · NeurIPS')).toBeInTheDocument()
    expect(first.getByText('Semantic Scholar')).toBeInTheDocument()
    expect(first.getByText('14×')).toBeInTheDocument()
    expect(first.getByRole('link', { name: 'Open “Attention is all you need” at its source' })).toHaveAttribute('href', 'https://doi.org/10.1/attention')
    const second = within(await rowOf('Podcasts als Lernmedium in der Lehrerbildung'))
    expect(second.getByText('Unverified')).toBeInTheDocument()
    expect(second.getByText('Hofer, S. · 2020 · no record found')).toBeInTheDocument()
    expect(second.getByRole('link', { name: 'Search for “Podcasts als Lernmedium in der Lehrerbildung”' })).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['Status', 'Reference', 'Found in', 'Seen', 'Last seen in', 'Actions'])
    expect(screen.getByText('1–2 of 1,284 references')).toBeInTheDocument()
    expect(screen.getByText('Page 1 of 52')).toBeInTheDocument()
    expect(screen.getByText('+12 in the last 24 hours · +36 in the last 7 days')).toBeInTheDocument()
    expect(api.listSeenReferences).toHaveBeenCalledWith(25, 0, null, null)
  })

  it('filters by status on the server and marks the chosen pill', async () => {
    render(<ReferenceLibrary />)
    const pills = within(await screen.findByRole('group', { name: 'Status' }))
    expect(pills.getByRole('button', { name: 'All 1,284' })).toHaveAttribute('aria-pressed', 'true')
    api.listSeenReferences.mockResolvedValue(page([podcasts], { matched: 53 }))
    fireEvent.click(pills.getByRole('button', { name: 'Unverified 53' }))
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, null, 'unverified'))
    expect(pills.getByRole('button', { name: 'Unverified 53' })).toHaveAttribute('aria-pressed', 'true')
    expect(pills.getByRole('button', { name: 'All 1,284' })).toHaveAttribute('aria-pressed', 'false')
    expect(await screen.findByText('1–1 of 53 references')).toBeInTheDocument()
    await waitFor(() => expect(screen.queryByText('Attention is all you need')).not.toBeInTheDocument())
  })

  it('searches on the server after a short pause and returns to the first page', async () => {
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 25, null, null))
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search by title, author, venue, year or DOI' }), { target: { value: ' hattie ' } })
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, 'hattie', null))
  })

  it('pages with Previous and Next and disables them at the ends', async () => {
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
    api.listSeenReferences.mockResolvedValue(page([podcasts], { matched: 26 }))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('26–26 of 26 references')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Previous' }))
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, null, null))
  })

  it('shows the empty library with its call to action and no search or table', async () => {
    api.listSeenReferences.mockResolvedValue(page([], { total: 0, matched: 0, counts: { all: 0, verified: 0, unverified: 0 }, recent_growth: { last_24_hours: 0, last_7_days: 0 } }))
    const onStartCheck = vi.fn()
    render(<ReferenceLibrary onStartCheck={onStartCheck} />)
    expect(await screen.findByRole('heading', { level: 2, name: 'Your library is empty' })).toBeInTheDocument()
    expectHeadingOutline()
    expect(screen.getByText('References are added automatically with your first check. There is nothing to set up.')).toBeInTheDocument()
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Check a document' }))
    expect(onStartCheck).toHaveBeenCalledTimes(1)
  })

  it('says when a search has no matches instead of calling the library empty', async () => {
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    api.listSeenReferences.mockResolvedValue(page([], { matched: 0, counts: { all: 0, verified: 0, unverified: 0 } }))
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'zzz' } })
    expect(await screen.findByText('No references match this search.')).toBeInTheDocument()
    // The pager still says how many references the library holds.
    expect(screen.getByText('0 of 1,284 references')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Your library is empty' })).not.toBeInTheDocument()
    expect(screen.getByRole('searchbox')).toHaveValue('zzz')
  })

  it('reports a load failure and retries', async () => {
    api.listSeenReferences.mockRejectedValueOnce({ response: { data: { detail: 'Database is locked' } } })
    render(<ReferenceLibrary />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Database is locked')
    expect(screen.queryByRole('heading', { name: 'Your library is empty' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Attention is all you need')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('opens the check a reference was last seen in', async () => {
    const onOpenCheck = vi.fn()
    render(<ReferenceLibrary onOpenCheck={onOpenCheck} />)
    fireEvent.click(await screen.findByRole('button', { name: 'ICDTE_DE5031_Bigler_chatti.docx' }))
    expect(onOpenCheck).toHaveBeenCalledWith(31)
    expect(within(await rowOf('Podcasts als Lernmedium in der Lehrerbildung')).queryByRole('button', { name: /Check #/ })).not.toBeInTheDocument()
  })

  it('removes one reference only after confirmation', async () => {
    api.removeSeenReference.mockResolvedValue({ data: { removed: true } })
    render(<ReferenceLibrary />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove “Attention is all you need” from the library' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Remove reference' }))
    expect(api.removeSeenReference).not.toHaveBeenCalled()
    api.listSeenReferences.mockResolvedValue(page([podcasts], { total: 1283, matched: 1283 }))
    fireEvent.click(dialog.getByRole('button', { name: 'Remove reference' }))
    await waitFor(() => expect(api.removeSeenReference).toHaveBeenCalledWith(attention))
    await waitFor(() => expect(screen.queryByText('Attention is all you need')).not.toBeInTheDocument())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('keeps the dialog open and explains a failed removal', async () => {
    api.removeSeenReference.mockRejectedValue({ response: { data: { detail: 'Not allowed' } } })
    render(<ReferenceLibrary />)
    fireEvent.click(await screen.findByRole('button', { name: 'Remove “Attention is all you need” from the library' }))
    const dialog = within(screen.getByRole('dialog'))
    fireEvent.click(dialog.getByRole('button', { name: 'Remove reference' }))
    expect(await dialog.findByRole('alert')).toHaveTextContent('Not allowed')
    expect(screen.getByText('Attention is all you need')).toBeInTheDocument()
  })

  it('clears the library after confirmation and adds references from earlier checks', async () => {
    api.clearSeenReferences.mockResolvedValue({ data: { removed: 2 } })
    api.backfillSeenReferences.mockResolvedValue({ data: { walked_checks: 3, walked_refs: 40, inserted: 5, updated: 35, skipped_no_identity: 0 } })
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    fireEvent.click(screen.getByRole('button', { name: 'Add references from earlier checks' }))
    expect(await screen.findByRole('status')).toHaveTextContent('Scanned 3 checks (40 references): 5 new, 35 already known, 0 skipped without an identifier.')
    expect(api.backfillSeenReferences).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Clear library' }))
    expect(api.clearSeenReferences).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Clear library' })).getByRole('button', { name: 'Clear library' }))
    await waitFor(() => expect(api.clearSeenReferences).toHaveBeenCalledTimes(1))
  })

  it('keeps refresh and the scan of earlier checks available in the empty library', async () => {
    api.listSeenReferences.mockResolvedValue(page([], { total: 0, matched: 0, counts: { all: 0, verified: 0, unverified: 0 } }))
    api.backfillSeenReferences.mockResolvedValue({ data: { walked_checks: 1, walked_refs: 2, inserted: 2, updated: 0, skipped_no_identity: 0 } })
    render(<ReferenceLibrary />)
    await screen.findByRole('heading', { name: 'Your library is empty' })
    expect(screen.getByRole('button', { name: 'Refresh' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Clear library' })).not.toBeInTheDocument()
    expect(screen.getByText('Library file: cache/refchecker.db')).toBeInTheDocument()
    api.listSeenReferences.mockResolvedValue(page([attention], { total: 2, matched: 2 }))
    fireEvent.click(screen.getByRole('button', { name: 'Add references from earlier checks' }))
    expect(await screen.findByText('Attention is all you need')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Scanned 1 checks (2 references): 2 new')
  })

  it('returns to the unfiltered empty state after clearing a filtered library', async () => {
    api.clearSeenReferences.mockResolvedValue({ data: { removed: 2 } })
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    fireEvent.click(screen.getByRole('button', { name: 'Unverified 53' }))
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, null, 'unverified'))
    api.listSeenReferences.mockResolvedValue(page([], { total: 0, matched: 0, counts: { all: 0, verified: 0, unverified: 0 } }))
    fireEvent.click(screen.getByRole('button', { name: 'Clear library' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Clear library' }))
    expect(await screen.findByRole('heading', { name: 'Your library is empty' })).toBeInTheDocument()
    expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, null, null)
    expect(screen.getByRole('heading', { level: 1, name: 'Reference library' })).toHaveFocus()
  })

  it('can still cancel a removal while earlier checks are being scanned', async () => {
    api.backfillSeenReferences.mockReturnValue(new Promise(() => {}))
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    fireEvent.click(screen.getByRole('button', { name: 'Add references from earlier checks' }))
    expect(screen.getByRole('button', { name: 'Add references from earlier checks' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Remove “Attention is all you need” from the library' }))
    const cancel = within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' })
    expect(cancel).toBeEnabled()
    fireEvent.click(cancel)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('steps back to the last page when the requested page is behind the end', async () => {
    api.listSeenReferences.mockResolvedValue(page([attention], { matched: 26 }))
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    api.listSeenReferences.mockImplementation((limit, offset) => Promise.resolve(page(offset >= 50 ? [] : [podcasts], { matched: 26 })))
    fireEvent.click(screen.getByRole('button', { name: 'Next' }))
    await screen.findByText('26–26 of 26 references')
    api.listSeenReferences.mockImplementation((limit, offset) => Promise.resolve(page(offset === 0 ? [attention] : [], { matched: 1 })))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    expect(await screen.findByText('1–1 of 1 reference')).toBeInTheDocument()
    expect(api.listSeenReferences).toHaveBeenLastCalledWith(25, 0, null, null)
  })

  it('shows a stored verdict that says more than unverified', async () => {
    api.listSeenReferences.mockResolvedValue(page([{ ...attention, status: 'warning' }, podcasts]))
    render(<ReferenceLibrary />)
    const first = within(await rowOf('Attention is all you need'))
    expect(first.getByText('Unverified')).toBeInTheDocument()
    expect(first.getByText('Last result: warning')).toBeInTheDocument()
    expect(within(await rowOf('Podcasts als Lernmedium in der Lehrerbildung')).queryByText(/Last result/)).not.toBeInTheDocument()
  })

  it('reloads when a check completes', async () => {
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    act(() => { window.dispatchEvent(new CustomEvent('refchecker:check-completed')) })
    await waitFor(() => expect(api.listSeenReferences).toHaveBeenCalledTimes(2))
  })

  it('works with a backend that sends no per-status counts', async () => {
    api.listSeenReferences.mockResolvedValue({ data: { total: 2, items: [attention, podcasts] } })
    render(<ReferenceLibrary />)
    await screen.findByText('Attention is all you need')
    const pills = within(screen.getByRole('group', { name: 'Status' }))
    expect(pills.getByRole('button', { name: 'All' })).toBeInTheDocument()
    expect(pills.getByRole('button', { name: 'Verified' })).toBeInTheDocument()
    expect(screen.getByText('1–2 of 2 references')).toBeInTheDocument()
  })
})
