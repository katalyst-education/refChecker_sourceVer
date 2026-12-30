import { fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import BatchSummaryView from './BatchSummaryView'
import { contrast } from '../../test/themeContrast'

const historyState = vi.hoisted(() => ({
  selectedBatch: null,
  isLoadingBatch: false,
  batchError: null,
  selectedBatchId: 'b1',
  selectBatch: vi.fn(),
  refreshBatch: vi.fn(),
  openBatchChild: vi.fn(),
  selectCheck: vi.fn(),
  ensureNewRefcheckItem: vi.fn(),
  clearSelection: vi.fn(),
  fetchHistory: vi.fn(),
}))

vi.mock('../../stores/useHistoryStore', () => {
  const useHistoryStore = (selector) => selector ? selector(historyState) : historyState
  useHistoryStore.getState = () => historyState
  return { useHistoryStore }
})
const api = vi.hoisted(() => ({ getTeams: vi.fn(() => Promise.resolve({ data: { teams: [] } })), deleteCheck: vi.fn(() => Promise.resolve()), cancelBatch: vi.fn() }))
vi.mock('../../utils/api', () => api)
vi.mock('../../utils/logger', () => ({ logger: { info: vi.fn(), warning: vi.fn(), error: vi.fn(), debug: vi.fn() } }))
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))
vi.mock('../Presence/PresenceAvatars', () => ({ default: () => null }))

const batch = {
  batch_id: 'b1',
  batch_label: 'Synthetic batch',
  checks: [
    { id: 1, status: 'completed', paper_title: 'Clean paper', total_refs: 3, refs_verified: 3 },
    { id: 2, status: 'completed', paper_title: 'Flawed paper', paper_source: 'https://example.org/p.pdf',
      total_refs: 6, errors_count: 1, warnings_count: 2, unverified_count: 1 },
    { id: 3, status: 'in_progress', paper_title: 'Running paper', total_refs: 2 },
    { id: 4, status: 'error', paper_title: 'Broken paper', failure_class: 'unreadable_file' },
    { id: 5, status: 'cancelled', paper_title: 'Stopped paper' },
  ],
}

const opaque = (value) => value && value !== 'transparent' && !/^rgba\(0, 0, 0, 0\)$/.test(value)
const surfaceOf = (element) => {
  for (let node = element; node && node !== document.body; node = node.parentElement) {
    const style = getComputedStyle(node)
    const fill = style.background || style.backgroundColor
    if (opaque(fill)) return fill
  }
  return 'var(--color-bg-primary)'
}
// Every element that sets its own text colour and carries its own text.
const coloredText = (root) => [...root.querySelectorAll('*')].filter(element =>
  (element.style.color || element.classList.contains('sv-dbtn'))
  && [...element.childNodes].some(node => node.nodeType === Node.TEXT_NODE && node.textContent.trim()))

afterEach(() => {
  historyState.selectedBatch = null
  historyState.batchError = null
  vi.clearAllMocks()
})

// B27: the batch summary had six serious axe contrast failures (status words,
// counter chips, Share batch, Delete all).
describe('Batch summary text contrast', () => {
  it.each(['light', 'dark'])('keeps every coloured label readable in %s, also with an active filter', theme => {
    historyState.selectedBatch = batch
    const { container } = render(<BatchSummaryView />)

    const assertAll = (state) => {
      const elements = coloredText(container)
      expect(elements.length).toBeGreaterThan(10)
      for (const element of elements) {
        const color = getComputedStyle(element).color || element.style.color
        expect(contrast(theme, color, surfaceOf(element)), state + ': ' + element.textContent.trim()).toBeGreaterThanOrEqual(4.5)
      }
    }
    assertAll('all')
    for (const label of ['Verified clean', 'Errors', 'Warnings', 'Unverified']) {
      fireEvent.click(screen.getByText(label).closest('button'))
      assertAll(label + ' filter')
      fireEvent.click(screen.getByText(label).closest('button'))
    }
  })
})

it('distinguishes an empty completed paper from verified clean papers', () => {
  historyState.selectedBatch = { ...batch, checks: [...batch.checks,
    { id: 6, status: 'completed', paper_title: 'Empty paper', total_refs: 0 },
  ] }
  render(<BatchSummaryView />)
  expect(screen.getByText('No references found')).toBeInTheDocument()
  expect(screen.getAllByText('✓ clean')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: /Verified clean/ }))
  expect(screen.getByText('Clean paper')).toBeInTheDocument()
  expect(screen.queryByText('Empty paper')).not.toBeInTheDocument()
  expect(screen.queryByText('Flawed paper')).not.toBeInTheDocument()
})

it('does not count a review-list-only paper as verified clean', () => {
  historyState.selectedBatch = { ...batch, checks: [
    { id: 6, status: 'completed', paper_title: 'Review list only', total_refs: 1, refs_verified: 0,
      errors_count: 0, warnings_count: 0, unverified_count: 0 },
  ] }
  render(<BatchSummaryView />)
  const filter = screen.getByRole('button', { name: /Verified clean/ })
  expect(within(filter).getByText('0')).toBeInTheDocument()
  expect(screen.queryByText('✓ clean')).not.toBeInTheDocument()
  fireEvent.click(filter)
  expect(screen.queryByText('Review list only')).not.toBeInTheDocument()
})

// V2: the emoji box rendered as a missing-glyph box without an emoji font.
describe('Batch summary header', () => {
  it('marks the batch with the Bulk layers icon of the recent checks, not an emoji', () => {
    historyState.selectedBatch = batch
    const { container } = render(<BatchSummaryView />)

    expect(container.textContent).not.toContain('📦')
    const icon = [...container.querySelectorAll('svg')].find(svg => svg.innerHTML.includes('M16,24a.9967.9967'))
    expect(icon).toBeDefined()
    expect(icon.getAttribute('aria-hidden')).toBe('true')
  })
})

// V4: way back, failure reason per row, and a quieter, confirmed "Delete all".
describe('Batch summary navigation and failures', () => {
  it('titles the loading state with an h1 that is not inside the status region', () => {
    historyState.isLoadingBatch = true
    try {
      render(<BatchSummaryView />)
      const title = screen.getByRole('heading', { level: 1, name: 'Loading batch…' })
      expect(title.closest('[role="status"]')).toBeNull()
      expect(screen.getByRole('status')).toHaveTextContent('Loading batch…')
      expect(screen.getAllByText('Loading batch…')).toHaveLength(1)
    } finally {
      historyState.isLoadingBatch = false
    }
  })

  it('offers Retry and a way back to Recent checks for a missing batch', () => {
    historyState.batchError = 'Batch not found'
    render(<BatchSummaryView />)
    expect(screen.getByRole('heading', { level: 1, name: 'Couldn’t load this batch' })).toBeVisible()
    expect(screen.getByText('Batch not found')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(historyState.selectBatch).toHaveBeenCalledWith('b1')
    const back = screen.getByRole('link', { name: 'Back to recent checks' })
    expect(back).toHaveAttribute('href', '/')
    fireEvent.click(back)
    expect(historyState.selectCheck).toHaveBeenCalledWith(-1)
  })

  it('returns to Recent checks from the batch', () => {
    historyState.selectedBatch = batch
    render(<BatchSummaryView />)
    fireEvent.click(screen.getByRole('button', { name: 'Recent checks' }))
    expect(historyState.ensureNewRefcheckItem).toHaveBeenCalled()
    expect(historyState.selectCheck).toHaveBeenCalledWith(-1)
  })

  it('names the failure class of each failed paper', () => {
    historyState.selectedBatch = { ...batch, checks: [...batch.checks, { id: 6, status: 'error', paper_title: 'Old failure', failure_class: 'ValueError' }] }
    render(<BatchSummaryView />)
    const broken = screen.getByText('Broken paper').parentElement
    expect(broken).toHaveTextContent('Failed · Unreadable file')
    expect(broken.querySelector('[title^="The file could not be read"]')).not.toBeNull()
    expect(screen.getByText('Old failure').parentElement).toHaveTextContent('Failed · Other')
    expect(screen.getByText('Clean paper').parentElement).not.toHaveTextContent('Failed')
  })

  it('keeps Delete all out of the header actions and deletes only after confirmation', async () => {
    historyState.selectedBatch = batch
    render(<BatchSummaryView />)
    const share = screen.getByRole('button', { name: /Share batch/ })
    const remove = screen.getByRole('button', { name: 'Cancel & delete all' })
    expect(share.parentElement.contains(remove)).toBe(false)
    expect(share.compareDocumentPosition(screen.getByText('Clean paper')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByText('Clean paper').compareDocumentPosition(remove) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(remove.style.borderStyle === 'none' || remove.style.border === '0px' || remove.style.border === '0').toBe(true)

    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    fireEvent.click(remove)
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining('An uploaded file or pasted text is deleted too'))
    expect(api.deleteCheck).not.toHaveBeenCalled()
    confirm.mockRestore()
  })
})
