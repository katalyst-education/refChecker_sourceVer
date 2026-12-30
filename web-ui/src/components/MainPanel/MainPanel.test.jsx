import { act, fireEvent, render, screen, within, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import MainPanel from './MainPanel'
import { useAuthStore } from '../../stores/useAuthStore'

const data = vi.hoisted(() => ({ check: {}, history: {}, createList: vi.fn() }))
vi.mock('../../stores/useCheckStore', () => ({
  useCheckStore: Object.assign((select) => select ? select(data.check) : data.check, { getState: () => data.check }),
}))
vi.mock('../../stores/useHistoryStore', () => ({
  useHistoryStore: Object.assign((select) => select ? select(data.history) : data.history, { getState: () => data.history }),
}))
vi.mock('../../utils/api', async load => ({
  ...await load(),
  createReferenceList: data.createList,
  getReferenceReextractions: vi.fn().mockResolvedValue({ data: { operations: [] } }),
}))
vi.mock('../../stores/useStyleStore', () => ({ useStyleStore: (select) => select({ format: 'apa', styleOptions: {} }) }))
vi.mock('./InputSection', () => ({ default: () => null }))
vi.mock('./StatusSection', () => ({ default: () => <div>Paper status</div> }))
vi.mock('./StatsSection', () => ({ default: () => <div>Check summary</div> }))
vi.mock('./ReferenceList', () => ({
  default: ({ references, activeList }) => activeList
    ? <div>Review list: {activeList.name}</div> : <div>Reference list: {references[0]?.title}</div>,
}))
vi.mock('./CorrectionsView', () => ({ default: () => <div>Correction details</div> }))
vi.mock('./PdfReviewWorkspace', () => ({ default: ({ checkId }) => <div>Reviewing document {checkId}</div> }))
vi.mock('./OnboardingBanner', () => ({ default: () => null }))
vi.mock('./GlobalDropZone', () => ({ default: () => null }))
vi.mock('../Library/ReferenceLibrary', () => ({
  default: ({ onOpenCheck, onStartCheck }) => (
    <section aria-label="Reference library">
      <button type="button" onClick={() => onOpenCheck(33)}>Last seen in check 33</button>
      <button type="button" onClick={() => onStartCheck()}>Start a check</button>
    </section>
  ),
}))
vi.mock('./BatchSummaryView', () => ({ default: () => null }))
vi.mock('./HealthBadge', () => ({ default: () => null }))
vi.mock('./RetractionResults', () => ({ default: () => <div>Retraction screening results</div> }))
vi.mock('./CitationIntegrity', () => ({
  default: ({ report, canRecheck }) => <div>Citation numbering {report?.badge?.label}{canRecheck && <button type="button">Re-check</button>}</div>,
}))

beforeEach(() => {
  useAuthStore.setState({ user: null, localModeConfirmed: false })
  data.check = { status: 'idle', references: [], stats: {}, currentCheckId: null, clearStatusFilter: vi.fn(), statusFilter: [] }
  data.history = { selectedCheckId: 12, selectedCheck: { id: 12, status: 'completed', total_refs: 1, paper_title: 'Paper A', results: [{ id: 'ref-a', title: 'Reference A', status: 'verified', errors: [], warnings: [] }] } }
})

const tab = (name) => fireEvent.click(screen.getByRole('tab', { name }))
const openView = (name) => {
  fireEvent.click(screen.getByRole('button', { name: 'More views' }))
  fireEvent.click(screen.getByRole('menuitem', { name }))
}

// The shell header owns the switch between the check workspace and the library.
describe('library view', () => {
  const library = () => screen.queryByRole('region', { name: 'Reference library' })

  it('shows the check unless the shell selects the library, and has no switch of its own', () => {
    const { rerender } = render(<MainPanel view={null} onViewChange={vi.fn()} />)
    expect(screen.getByRole('heading', { name: 'Paper A' })).toBeVisible()
    expect(library()).toBeNull()
    expect(screen.queryByRole('button', { name: /Seen References|Current check/ })).toBeNull()

    rerender(<MainPanel view="seen" onViewChange={vi.fn()} />)
    expect(library()).toBeVisible()
    expect(screen.queryByRole('heading', { name: 'Paper A' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Seen References|Current check/ })).toBeNull()

    rerender(<MainPanel />)
    expect(screen.getByRole('heading', { name: 'Paper A' })).toBeVisible()
    expect(screen.queryByRole('button', { name: /Seen References|Current check/ })).toBeNull()
  })

  it('opens the last seen check and asks the shell to leave the library', () => {
    data.history.selectCheck = vi.fn()
    const onViewChange = vi.fn()
    render(<MainPanel view="seen" onViewChange={onViewChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Last seen in check 33' }))

    expect(data.history.selectCheck).toHaveBeenCalledWith(33, { force: true })
    expect(onViewChange).toHaveBeenCalledWith(null)
  })

  it('starts a check through the shell and leaves the library on a new check navigation', () => {
    const onViewChange = vi.fn()
    const onStartCheck = vi.fn()
    const { rerender } = render(<MainPanel view="seen" onViewChange={onViewChange} onStartCheck={onStartCheck} />)
    fireEvent.click(screen.getByRole('button', { name: 'Start a check' }))
    expect(onStartCheck).toHaveBeenCalledOnce()
    expect(onViewChange).not.toHaveBeenCalled()

    rerender(<MainPanel view="seen" onViewChange={onViewChange} onStartCheck={onStartCheck} checkNavigation={1} />)
    expect(onViewChange).toHaveBeenCalledWith(null)
  })

  it('does not ask the shell for the view it already shows', () => {
    const onViewChange = vi.fn()
    render(<MainPanel view={null} onViewChange={onViewChange} checkNavigation={1} />)
    expect(onViewChange).not.toHaveBeenCalled()
  })
})

// Shared checks are readable for the team, but the server re-checks for the owner only.
describe('re-checking the citation numbering', () => {
  it.each([
    ['the owner', { user: { id: 7 } }, 7, true],
    ['a team member', { user: { id: 8 } }, 7, false],
    ['an admin who does not own the check', { user: { id: 8, is_admin: true } }, 7, false],
    ['the local user', { localModeConfirmed: true }, null, true],
    ['the local user of a check saved with an account', { localModeConfirmed: true }, 7, true],
    ['a reader whose sign-in could not be confirmed', {}, 7, false],
  ])('is decided by ownership for %s', (_who, auth, owner, offered) => {
    useAuthStore.setState(auth)
    data.history.selectedCheck.user_id = owner
    render(<MainPanel />)

    expect(screen.getByText(/^Citation numbering/)).toBeInTheDocument()
    expect(screen.queryAllByRole('button', { name: 'Re-check', hidden: true })).toHaveLength(offered ? 1 : 0)
  })
})

describe('reference review', () => {
  it('explains that a missing check could have been deleted and offers a way back', () => {
    data.history = { selectedCheckId: 9999, selectedCheck: null, detailError: true, detailErrorStatus: 404 }
    const onStartCheck = vi.fn()
    render(<MainPanel onStartCheck={onStartCheck} />)
    expect(screen.getByRole('heading', { name: 'Check not found' })).toBeVisible()
    expect(screen.getByText(/does not exist or may have been deleted/i)).toBeVisible()
    fireEvent.click(screen.getByRole('link', { name: 'Back to recent checks' }))
    expect(onStartCheck).toHaveBeenCalledOnce()
  })

  it('shows verification results and review tools', () => {
    data.history.selectedCheck.citation_order = { badge: { label: 'consistent' } }
    render(<MainPanel />)
    const tabs = within(screen.getByRole('tablist', { name: 'Check views' }))
    expect(tabs.getAllByRole('tab').map(el => el.textContent)).toEqual(['References', 'Chat & summarize'])
    expect(tabs.getByRole('tab', { name: 'References' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { name: 'Paper A' }).parentElement).toHaveTextContent('1 reference: 1 verified')
    expect(screen.getByText('Retraction screening results')).toBeVisible()
    expect(screen.getByText('Citation numbering consistent')).toBeVisible()
    expect(screen.queryByRole('tab', { name: /Explore literature|Related papers|Suggested papers|Citation graph/ })).toBeNull()
    openView('Check details')
    expect(screen.getByText('Check summary')).toBeVisible()
  })

  it.each(['completed', 'cancelled'])('says when parts of the bibliography of a %s check could not be read, and only then', status => {
    data.history.selectedCheck = { ...data.history.selectedCheck, status }
    const { rerender } = render(<MainPanel />)
    expect(screen.queryByText(/reference list may be incomplete/i)).toBeNull()
    data.history.selectedCheck = { ...data.history.selectedCheck, incomplete_extraction: { failed_chunks: 1, total_chunks: 3 } }
    rerender(<MainPanel />)
    expect(screen.getByText(/reference list may be incomplete: 1 of 3 parts/i)).toBeVisible()
  })

  it('reports the number of printed bibliography entries that could not be extracted', () => {
    data.history.selectedCheck = { ...data.history.selectedCheck, incomplete_extraction: { missing_entries: 1, total_entries: 4 } }
    render(<MainPanel />)
    expect(screen.getByText(/reference list may be incomplete: 1 of 4 printed entries/i)).toBeVisible()
  })

  it.each([
    [[23], ': [23].'],
    [[1, 2, 3, 4, 5, 6, 7], ': [1], [2], [3], [4], [5] and 2 more.'],
    [undefined, '.'], // saved before the numbers were kept
  ])('names the missing entries (%s)', (numbers, end) => {
    data.history.selectedCheck = { ...data.history.selectedCheck,
      incomplete_extraction: { missing_entries: numbers?.length ?? 1, total_entries: 41, missing_numbers: numbers } }
    render(<MainPanel />)
    const notice = screen.getByText(/reference list may be incomplete/i)
    expect(notice.textContent).toBe('The reference list may be incomplete: ' + (numbers?.length ?? 1) + ' of 41 printed entries could not be extracted' + end)
    expect(notice.closest('[role="status"]').querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
  })

  it('keeps 36 rows and tiles for 36 UIDs from live through saved detail, including three unnumbered refs', () => {
    const total = 36
    const live = Array.from({ length: total }, (_, index) => ({
      ref_uid: 'synthetic-' + index, index, title: 'Synthetic reference ' + (index + 1), status: 'verified',
      ...(index < 33 && { entry_number: index + 1 }),
    }))
    data.check = { ...data.check, status: 'checking', currentCheckId: 12, references: live,
      stats: { total_refs: total, processed_refs: total }, databaseProgress: {} }
    data.history.selectedCheck = { ...data.history.selectedCheck, status: 'in_progress', total_refs: total, results: [] }
    const { rerender } = render(<MainPanel />)

    const expectCounts = () => {
      const paper = within(screen.getByRole('region', { name: 'Document' }))
      const grid = within(screen.getByRole('list', { name: 'References by status' }))
      expect(paper.getAllByRole('button', { name: /Synthetic reference/ })).toHaveLength(total)
      expect(grid.getAllByRole('listitem')).toHaveLength(total)
      expect(grid.getAllByRole('button')).toHaveLength(total)
      expect(grid.getAllByRole('button', { name: /\(list position\)/ })).toHaveLength(3)
    }
    fireEvent.click(screen.getByRole('button', { name: /^Show \d+ more references/ }))
    expectCounts()

    data.check = { ...data.check, status: 'completed' }
    data.history.selectedCheck = { ...data.history.selectedCheck, status: 'completed',
      results: live.map((ref, index) => ({ ...ref, index: index + 1, title: index === 0 ? ref.title + ' (saved)' : ref.title })) }
    rerender(<MainPanel />)

    expectCounts()
    expect(screen.getByRole('button', { name: /^Reference 1: Synthetic reference 1 \(saved\)/ })).toBeVisible()
  })

  it('opens the document for the selected completed check', () => {
    render(<MainPanel />)
    openView('Original document')
    expect(screen.getByText('Reviewing document 12')).toBeVisible()
    tab('References')
    expect(screen.queryByText('Reviewing document 12')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Document' })).toBeVisible()
  })

  it('can open corrections and return to the cited reference', () => {
    render(<MainPanel />)
    openView('Corrections overview')
    expect(screen.getByText('Correction details')).toBeVisible()
    act(() => window.dispatchEvent(new CustomEvent('refchecker:focus-reference', { detail: { refId: 'ref-a' } })))
    expect(screen.queryByText('Correction details')).not.toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Reference A' })).toBeVisible()
  })

  it('opens saved review lists and adds a custom tab for this check', async () => {
    const further = { id: 'further_checks', name: 'Further Checks' }
    const missing = { id: 'could_not_find', name: 'Could not Find' }
    const created = { id: 'custom', name: 'Ask librarian' }
    data.history.selectedCheck.reference_lists = [further, missing]
    data.history.selectedCheck.results.push({
      title: 'Filed citation', id: 'filed-citation', review_list: further.id, status: 'verified',
    })
    data.history.updateCheckReferenceLists = vi.fn((_id, lists) => {
      data.history.selectedCheck.reference_lists = lists
    })
    data.createList.mockResolvedValue({ data: { list: created, lists: [further, missing, created] } })
    const { rerender } = render(<MainPanel />)

    const results = within(screen.getByRole('tablist', { name: 'Check views' }))
    expect(results.getAllByRole('tab').map(el => el.textContent)).toEqual([
      'References', 'Chat & summarize', 'Further Checks1', 'Could not Find0',
    ])
    tab(/^Further Checks/)
    const paper = within(screen.getByRole('region', { name: 'Document' }))
    expect(paper.getByRole('button', { name: /Filed citation/ })).toBeVisible()
    expect(paper.queryByText(/No references in this list yet/)).not.toBeInTheDocument()
    expect(paper.queryByRole('button', { name: /Reference A/ })).not.toBeInTheDocument()
    openView('Classic reference list')
    expect(screen.getByText('Review list: Further Checks')).toBeVisible()
    const back = screen.getByRole('button', { name: 'Back to the document view' })
    expect(back).toHaveFocus()
    fireEvent.click(back)
    expect(screen.getByRole('button', { name: 'More views' })).toHaveFocus()
    expect(results.getByRole('tab', { name: /^Further Checks/ })).toHaveAttribute('aria-selected', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'New list' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'List name' }), { target: { value: 'Ask librarian' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create list' }))

    await waitFor(() => expect(data.history.updateCheckReferenceLists).toHaveBeenCalledWith(12, [further, missing, created]))
    rerender(<MainPanel />)
    expect(results.getByRole('tab', { name: /Ask librarian/ })).toHaveAttribute('aria-selected', 'true')
    expect(data.createList).toHaveBeenCalledWith(12, 'Ask librarian')
    // The alternate view unmounts the original document region.
    const message = within(screen.getByRole('region', { name: 'Document' })).getByText(
      'No references in this list yet. Add a reference to a list with the Save button.',
    )
    expect(message).toBeVisible()
    const icon = message.querySelector('svg')
    expect(icon).toBeVisible()
    expect(icon).toHaveAttribute('aria-hidden', 'true')
    expect(icon).toHaveAttribute('focusable', 'false')
  })
})

describe('loading a check', () => {
  it('titles the view with an h1 that is not inside the status region', () => {
    data.history = { ...data.history, selectedCheck: null, isLoadingDetail: true }
    render(<MainPanel />)
    const title = screen.getByRole('heading', { level: 1, name: 'Loading check…' })
    expect(title.closest('[role="status"]')).toBeNull()
    expect(screen.getByRole('status')).toHaveTextContent('Loading check…')
    expect(screen.getAllByText('Loading check…')).toHaveLength(1)
  })
})
