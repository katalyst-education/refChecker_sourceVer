import { cleanup, render, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import HistoryItem from './HistoryItem'
import StatsSection from '../MainPanel/StatsSection'

const state = vi.hoisted(() => ({ check: {}, history: {}, style: {} }))
vi.mock('../../stores/useCheckStore', () => {
  const useCheckStore = selector => selector ? selector(state.check) : state.check
  useCheckStore.getState = () => state.check
  return { useCheckStore }
})
vi.mock('../../stores/useHistoryStore', () => ({ useHistoryStore: () => state.history }))
vi.mock('../../stores/useStyleStore', () => ({ useStyleStore: selector => selector(state.style) }))
vi.mock('../../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

const reference = (status, extra = {}) => ({ status, errors: [], warnings: [], suggestions: [], ...extra })
const warning = () => ({ warning_type: 'year', cited_value: 2020, actual_value: 2022 })
const unverified = () => ({ error_type: 'unverified', error_details: 'Source unavailable' })

function savedReferences() {
  return [
    ...Array.from({ length: 162 }, () => reference('verified')),
    ...Array.from({ length: 19 }, (_, i) => reference('error', {
      errors: [{ error_type: 'title', cited_value: 'Wrong work', actual_value: 'Different work' },
        ...(i < 6 ? [unverified()] : [])],
    })),
    ...Array.from({ length: 41 }, () => reference('warning', { warnings: [warning()] })),
    reference('warning', { warnings: [{ warning_type: 'title', cited: 'A study', actual_value: 'A study.' }] }),
    ...Array.from({ length: 39 }, () => reference('unverified', { errors: [unverified()] })),
  ]
}

function partialLiveReferences(padded) {
  const partial = [
    ...Array.from({ length: 17 }, () => reference('verified')),
    reference('error', { errors: [{ error_type: 'title', cited_value: 'Wrong', actual_value: 'Other' }] }),
    ...Array.from({ length: 5 }, (_, i) => reference('warning', {
      warnings: [warning()], errors: i < 2 ? [unverified()] : [],
    })),
    ...Array.from({ length: 5 }, () => reference('unverified', { errors: [unverified()] })),
  ]
  return padded ? [...partial, ...Array.from({ length: 262 - partial.length }, () => reference('pending'))] : partial
}

function savedCheck(results = savedReferences(), status = 'completed') {
  return { id: 27, paper_title: 'Saved dissertation', status, total_refs: 262,
    processed_refs: 262, refs_verified: 162, refs_with_errors: 19,
    refs_with_warnings_only: 42, unverified_count: 45, results }
}

function readSidebarCounts(root) {
  const nodes = [...root.querySelectorAll('span[title]')]
  const count = pattern => Number(nodes.find(node => pattern.test(node.title))?.textContent || 0)
  return {
    verified: count(/^\d+ verified references?$/),
    errors: count(/^\d+ refs? with (an error|errors)$/),
    warnings: count(/^\d+ refs? with (a warning|warnings)$/),
    unverified: count(/^\d+ unverified refs?$/),
  }
}

function renderCard(item) {
  const rendered = render(<HistoryItem item={item} isSelected={state.history.selectedCheckId === item.id} />)
  return { ...rendered, card: rendered.container.querySelector('[data-history-item]') }
}

beforeEach(() => {
  state.check = { currentCheckId: 27, sessionId: 'session', status: 'completed',
    references: partialLiveReferences(true), stats: { total_refs: 262, processed_refs: 28 },
    cancelCheck: vi.fn(), statusFilter: [], setStatusFilter: vi.fn() }
  state.history = { selectedCheckId: null, selectedCheck: null,
    selectCheck: vi.fn(), updateLabel: vi.fn(), deleteCheck: vi.fn(), updateHistoryProgress: vi.fn() }
  state.style = { format: 'plaintext' }
})
afterEach(cleanup)

describe('HistoryItem chooses the same reference source as the selected Summary', () => {
  it.each([false, true])('uses saved completed rows when the stale live array is padded=%s', padded => {
    state.check.references = partialLiveReferences(padded)
    const { card } = renderCard(savedCheck())
    expect(readSidebarCounts(card)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 45 })
    expect(within(card).getByText('262 refs')).toBeInTheDocument()
  })

  it.each(['checking', 'in_progress'])('preserves live data while the current check is %s', status => {
    state.check.status = status
    const item = savedCheck([], 'in_progress')
    state.history.selectedCheckId = item.id
    state.history.selectedCheck = savedCheck()
    const { card } = renderCard(item)
    expect(readSidebarCounts(card)).toEqual({ verified: 17, errors: 1, warnings: 5, unverified: 7 })
    expect(within(card).getByText('28/262')).toBeInTheDocument()
  })

  it.each(['completed', 'cancelled', 'error'])('uses matching selected detail after terminal status %s', status => {
    state.check.status = status
    state.history.selectedCheckId = 27
    state.history.selectedCheck = savedCheck(savedReferences(), status)
    const { card } = renderCard(savedCheck(partialLiveReferences(true), status))
    expect(readSidebarCounts(card)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 45 })
  })

  it('updates completed badges after selected detail is edited and reverified', () => {
    const item = savedCheck()
    state.history.selectedCheckId = item.id
    state.history.selectedCheck = item
    const { card, rerender } = renderCard(item)
    expect(readSidebarCounts(card).errors).toBe(19)
    const results = item.results.map((ref, index) => index === 162 ? reference('verified') : ref)
    state.history.selectedCheck = { ...item, results }
    rerender(<HistoryItem item={{ ...item }} isSelected />)
    expect(readSidebarCounts(card)).toEqual({ verified: 164, errors: 18, warnings: 41, unverified: 44 })
  })

  it('uses its saved history item when a different detail is selected', () => {
    state.history.selectedCheckId = 99
    state.history.selectedCheck = { ...savedCheck(partialLiveReferences(true)), id: 99 }
    const { card } = renderCard(savedCheck())
    expect(readSidebarCounts(card)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 45 })
  })

  it.each(['plaintext', 'apa', 'ieee', 'harvard', 'chicago', 'vancouver', 'bibtex', 'ris'])(
    'matches style-filtered Summary badges for %s', format => {
      state.style.format = format
      const detail = savedCheck()
      state.history.selectedCheckId = detail.id
      state.history.selectedCheck = detail
      const { container } = render(<>
        <HistoryItem item={savedCheck(partialLiveReferences(true))} isSelected />
        <div data-testid="summary"><StatsSection stats={detail} references={detail.results} isComplete /></div>
      </>)
      const sidebar = readSidebarCounts(container.querySelector('[data-history-item]'))
      const summary = within(container.querySelector('[data-testid="summary"]'))
      expect(summary.getByTitle(/references? fully verified/).textContent).toBe(String(sidebar.verified))
      expect(summary.getByTitle(/references? with (an error|errors)$/).textContent).toBe(String(sidebar.errors))
      expect(summary.getByTitle(/references? with (a warning|warnings) only/).textContent).toBe(String(sidebar.warnings))
      expect(within(summary.getByTitle(/references? could not be verified/))
        .getByText(String(sidebar.unverified))).toBeInTheDocument()
      expect(sidebar).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 45 })
    },
  )
})
