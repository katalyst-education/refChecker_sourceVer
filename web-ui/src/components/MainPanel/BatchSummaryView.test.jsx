import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import BatchSummaryView from './BatchSummaryView'
import { contrast } from '../../test/themeContrast'

const historyState = vi.hoisted(() => ({
  selectedBatch: null,
  isLoadingBatch: false,
  batchError: null,
  selectedBatchId: 'b1',
  selectBatch: vi.fn(),
  openBatchChild: vi.fn(),
}))

vi.mock('../../stores/useHistoryStore', () => {
  const useHistoryStore = (selector) => selector ? selector(historyState) : historyState
  useHistoryStore.getState = () => historyState
  return { useHistoryStore }
})
vi.mock('../../utils/api', () => ({ getTeams: vi.fn(() => Promise.resolve({ data: { teams: [] } })) }))
vi.mock('../../utils/logger', () => ({ logger: { info: vi.fn(), warning: vi.fn(), error: vi.fn(), debug: vi.fn() } }))
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))
vi.mock('../Presence/PresenceAvatars', () => ({ default: () => null }))

const batch = {
  batch_id: 'b1',
  batch_label: 'Synthetic batch',
  checks: [
    { id: 1, status: 'completed', paper_title: 'Clean paper', total_refs: 3 },
    { id: 2, status: 'completed', paper_title: 'Flawed paper', paper_source: 'https://example.org/p.pdf',
      total_refs: 6, errors_count: 1, warnings_count: 2, unverified_count: 1 },
    { id: 3, status: 'in_progress', paper_title: 'Running paper', total_refs: 2 },
    { id: 4, status: 'error', paper_title: 'Broken paper' },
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

afterEach(() => { historyState.selectedBatch = null })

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

// V2: the emoji box rendered as a missing-glyph box without an emoji font.
describe('Batch summary header', () => {
  it('marks the batch with the Bulk layers icon of the recent checks, not an emoji', () => {
    historyState.selectedBatch = batch
    const { container } = render(<BatchSummaryView />)

    expect(container.textContent).not.toContain('📦')
    const icon = container.querySelector('svg')
    expect(icon).not.toBeNull()
    expect(icon.getAttribute('aria-hidden')).toBe('true')
    expect(icon.innerHTML).toContain('M16,24a.9967.9967')
  })
})
