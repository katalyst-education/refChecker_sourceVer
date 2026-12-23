import { Blob } from 'node:buffer'
import { act, render, fireEvent, cleanup, screen, within, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// R45 acceptance: a vitest comparing the SHARE video counts to the
// StatsSection video counts for the SAME article. ShareModal and StatsSection
// each independently derive the per-article video `stats` (style-aware
// buildReferenceSummary → { total, verified, warnings, errors, unverified }).
// This test renders BOTH surfaces against identical inputs, captures the
// `stats` prop each one feeds to ShareAnimationCanvas, and asserts they are
// deep-equal — so any future drift in either grouping fails CI.

// --- Capture every ShareAnimationCanvas render -----------------------------
// ShareModal imports it as './ShareAnimationCanvas' and StatsSection imports
// it as '../Modals/ShareAnimationCanvas'; both resolve to the SAME physical
// module, so a single mock catches both surfaces. We snapshot the array after
// each separate render to attribute the props to the surface just rendered.
const canvasProps = []
vi.mock('./ShareAnimationCanvas', () => ({
  default: (props) => {
    canvasProps.push(props)
    return <div data-testid="share-video" />
  },
}))
// `lastCanvasStats()` returns the stats of the most recent canvas render.
const lastCanvasStats = () => canvasProps[canvasProps.length - 1]?.stats

// StatsSection animates HealthBadge with anime.js; resolve it synchronously.
vi.mock('animejs', () => ({
  default: (opts) => {
    if (opts && typeof opts.update === 'function') opts.update()
    if (opts && typeof opts.complete === 'function') opts.complete()
    return { pause: vi.fn() }
  },
}))

vi.mock('../../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

// ShareModal's API surface — never called in this render path, but imported.
vi.mock('../../utils/api', () => ({
  exportCheckFile: vi.fn(),
  exportBatchFile: vi.fn(),
  getExportCapabilities: vi.fn().mockResolvedValue({ data: { pdf: true } }),
}))

vi.mock('../../utils/reportDownload', async (importOriginal) => ({
  ...await importOriginal(),
  downloadBlob: vi.fn(),
}))
import { downloadBlob } from '../../utils/reportDownload'

// --- Store mocks faithful to both surfaces' selector usage -----------------
// ShareModal calls useCheckStore() with NO selector (whole store) and reads
// `.references` / `.stats`. StatsSection calls it WITH a
// selector for statusFilter/setStatusFilter and uses getState(). The mock must
// honour both call shapes.
const checkState = {
  references: [],
  stats: {},
  statusFilter: [],
  setStatusFilter: vi.fn(),
  clearStatusFilter: vi.fn(),
}
vi.mock('../../stores/useCheckStore', () => {
  const useCheckStore = (selector) => (selector ? selector(checkState) : checkState)
  useCheckStore.getState = () => checkState
  return { useCheckStore }
})

// ShareModal pulls the article's references/AI/status from the selected check.
let historyState = { selectedCheck: null }
vi.mock('../../stores/useHistoryStore', () => {
  const useHistoryStore = (selector) => (selector ? selector(historyState) : historyState)
  useHistoryStore.getState = () => historyState
  return { useHistoryStore }
})

// Both surfaces read the active citation style from the same store; the same
// format must drive both so the style-aware filtering is identical.
let styleState = { format: 'ieee' }
vi.mock('../../stores/useStyleStore', () => {
  const useStyleStore = (selector) => (selector ? selector(styleState) : styleState)
  useStyleStore.getState = () => styleState
  return { useStyleStore }
})

import { exportCheckFile, exportBatchFile, getExportCapabilities } from '../../utils/api'
import ShareModal from './ShareModal'
import StatsSection from '../MainPanel/StatsSection'

const makeRef = (status, { errors = [], warnings = [], ...rest } = {}) => ({
  status,
  errors,
  warnings,
  ...rest,
})

// A spread of statuses that exercises every bucket the grouping touches:
// 3 error refs (2 also warn), 2 warning-only, 1 verified, 1 unverified.
const references = [
  makeRef('error', {
    errors: [{ error_type: 'author', message: 'author mismatch' }],
    warnings: [{ message: 'year is approximate' }],
  }),
  makeRef('error', {
    errors: [{ error_type: 'title', message: 'title mismatch' }],
    warnings: [{ message: 'venue differs' }],
  }),
  makeRef('error', {
    errors: [{ error_type: 'year', message: 'wrong year' }],
  }),
  makeRef('warning', { warnings: [{ message: 'year off by 1' }] }),
  makeRef('warning', { warnings: [{ message: 'venue not found' }] }),
  makeRef('verified'),
  makeRef('unverified', {
    title: 'A reference not found in configured sources',
    authors: ['Unknown'],
  }),
]

const stats = { total_refs: 7, processed_refs: 7 }

// Render the share surface in isolation and return the stats it fed the canvas.
function renderShareStats() {
  canvasProps.length = 0
  render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
  const s = lastCanvasStats()
  cleanup()
  return s
}

// Render the stats surface in isolation; optionally read the visible chips
// before tearing it down. Returns { stats, chips }.
function renderStatsSection(readChips = false) {
  canvasProps.length = 0
  render(
    <StatsSection
      stats={stats}
      isComplete={true}
      references={references}
      paperTitle="Parity Paper"
      paperSource="https://example.com/parity"
      videoKey="statvid-42"
    />
  )
  const s = lastCanvasStats()
  let chips = null
  if (readChips) {
    const verChip = screen.getByTitle(/references? fully verified/i)
    const warnChip = screen.getByTitle(/references? with warnings only/i)
    const errChips = screen.getAllByTitle(/references? with errors/i)
    chips = {
      verified: Number(within(verChip).getByText(/^\d+$/).textContent),
      warnings: Number(within(warnChip).getByText(/^\d+$/).textContent),
      errors: errChips
        .map((c) => within(c).queryByText(/^\d+$/))
        .filter(Boolean)
        .map((n) => Number(n.textContent))[0],
    }
  }
  cleanup()
  return { stats: s, chips }
}

beforeEach(() => {
  canvasProps.length = 0
  checkState.statusFilter = []
  historyState = {
    selectedCheck: {
      id: 42,
      status: 'completed',
      results: references,
    },
  }
  styleState = { format: 'ieee' }
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

// Bug B / R45: the share card/video must show the SAME counts the user sees in
// the StatsSection results bar. StatsSection no longer renders the animation
// inline (it lives only in the Share popup), so parity is now measured against
// the visible bar chips.
describe('ShareModal video counts equal the StatsSection results bar (R45 / Bug-B)', () => {
  it('feeds ShareAnimationCanvas the SAME {verified,warnings,errors} the bar shows', () => {
    const { chips } = renderStatsSection(true)
    const shareStats = renderShareStats()

    expect(shareStats).toBeTruthy()
    // Equal to the visible bar chips — errors un-grouped (3, not 4).
    expect(shareStats.verified).toBe(chips.verified) // 1
    expect(shareStats.warnings).toBe(chips.warnings) // 2
    expect(shareStats.errors).toBe(chips.errors)     // 3
    expect(shareStats).toEqual({ total: 7, verified: 1, warnings: 2, errors: 3 })
  })

  it('stays equal to the bar when the citation style changes', () => {
    // Both consume the same useStyleStore.format, so a style change applies to
    // both surfaces; the share counts must still equal the bar chips.
    styleState = { format: 'apa' }

    const { chips } = renderStatsSection(true)
    const shareStats = renderShareStats()

    expect(shareStats.verified).toBe(chips.verified)
    expect(shareStats.warnings).toBe(chips.warnings)
    expect(shareStats.errors).toBe(chips.errors)
  })
})

describe('report downloads', () => {
  it.each([
    ['paper.docx', 'paper-SourceVerifier-report.docx'],
    ['server-title-SourceVerifier-report.docx', 'server-title-SourceVerifier-report.docx'],
  ])('uses a distinct Word report download name for server header %s', async (filename, expected) => {
    vi.useFakeTimers()
    try {
      const data = new Blob(['mock Word report'])
      exportCheckFile.mockResolvedValueOnce({ data, headers: { 'content-disposition': `attachment; filename="${filename}"` } })
      render(<ShareModal checkId={42} title="paper.docx" onClose={() => {}} />)
      fireEvent.click(screen.getByRole('button', { name: 'Word' }))
      fireEvent.click(screen.getByRole('button', { name: 'Download Word' }))
      await act(async () => vi.advanceTimersByTimeAsync(1800))
      expect(downloadBlob).toHaveBeenCalledWith(data, expected)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the server detail when a PDF download returns a JSON blob with status 501', async () => {
    const detail = 'PDF engine (PyMuPDF) is unavailable — choose HTML or Markdown.'
    const body = new Blob([JSON.stringify({ detail })], { type: 'application/json' })
    exportCheckFile.mockRejectedValueOnce({
      message: 'Request failed with status code 501',
      response: { status: 501, data: body },
    })
    render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'PDF' }))
    fireEvent.click(screen.getByRole('button', { name: 'Download PDF' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.getByRole('button', { name: 'PDF' })).toBeDisabled()
  })

  it('disables PDF and explains why when the server reports it is unavailable', async () => {
    const reason = 'PDF engine (PyMuPDF) is too old to render reports — choose HTML or Markdown.'
    getExportCapabilities.mockResolvedValueOnce({ data: { pdf: false, pdf_reason: reason } })
    render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
    const pdf = screen.getByRole('button', { name: 'PDF' })
    await waitFor(() => expect(pdf).toBeDisabled())
    expect(pdf).toHaveAccessibleDescription(reason)
    expect(screen.getByText(reason)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Download HTML' })).toBeEnabled()
    expect(exportCheckFile).not.toHaveBeenCalled()
  })

  it('defaults to the full reference list and has a single download button', () => {
    render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
    const corrections = screen.getByRole('checkbox', { name: 'Suggested corrections' })
    expect(screen.getByRole('checkbox', { name: 'Full reference list' })).toBeChecked()
    expect(screen.getAllByRole('button', { name: /^Download / })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: /quick link|publish to web|done/i })).toBeNull()
    fireEvent.click(corrections)
    fireEvent.click(screen.getByRole('button', { name: 'PDF' }))
    exportCheckFile.mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(screen.getByRole('button', { name: 'Download PDF' }))
    expect(exportCheckFile).toHaveBeenCalledWith(42, {
      fmt: 'pdf', corrections: true, summary: expect.objectContaining({ totalRefs: 7 }),
    })
  })

  it('downloads the selected custom lists instead of the full reference list', () => {
    historyState.selectedCheck.reference_lists = [
      { id: 'further_checks', name: 'Further Checks' },
      { id: 'review', name: 'Review with colleague' },
      { id: 'library', name: 'Ask librarian' },
    ]
    render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
    const full = screen.getByRole('checkbox', { name: 'Full reference list' })
    const review = screen.getByRole('checkbox', { name: 'Review with colleague' })
    const library = screen.getByRole('checkbox', { name: 'Ask librarian' })
    const download = screen.getByRole('button', { name: 'Download HTML' })
    expect(screen.queryByRole('checkbox', { name: 'Further Checks' })).toBeNull()
    fireEvent.click(review)
    expect(full).not.toBeChecked()
    fireEvent.click(full)
    expect(review).not.toBeChecked()
    fireEvent.click(full)
    expect(download).toBeDisabled()
    fireEvent.click(review)
    fireEvent.click(library)
    exportCheckFile.mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(download)
    expect(exportCheckFile).toHaveBeenCalledWith(42, {
      fmt: 'html', corrections: false, summary: undefined, review_lists: ['review', 'library'],
    })
  })

  it('lets the server count the whole report when references are filed in review lists', () => {
    historyState.selectedCheck.results = [...references, makeRef('verified', { review_list: 'further_checks' })]
    render(<ShareModal checkId={42} title="Parity Paper" onClose={() => {}} />)
    exportCheckFile.mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(screen.getByRole('button', { name: 'Download HTML' }))
    expect(exportCheckFile).toHaveBeenCalledWith(42, { fmt: 'html', corrections: false, summary: undefined })
  })

  it('downloads complete batch reports', () => {
    render(<ShareModal batchId="batch-1" title="Batch" onClose={() => {}} />)
    exportBatchFile.mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(screen.getByRole('button', { name: 'Download HTML' }))
    expect(exportBatchFile).toHaveBeenCalledWith('batch-1', { fmt: 'html', corrections: false })
  })

  it('distinguishes same-named custom lists in different papers in a batch', () => {
    historyState.selectedBatch = { batch_id: 'batch-1', checks: [
      { id: 1, paper_title: 'Paper A', reference_lists: [{ id: 'first', name: 'Review' }] },
      { id: 2, paper_title: 'Paper B', reference_lists: [{ id: 'second', name: 'Review' }] },
    ] }
    render(<ShareModal batchId="batch-1" title="Batch" onClose={() => {}} />)
    expect(screen.getByRole('checkbox', { name: 'Review (Paper A)' })).not.toBeChecked()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Review (Paper B)' }))
    exportBatchFile.mockReturnValueOnce(new Promise(() => {}))
    fireEvent.click(screen.getByRole('button', { name: 'Download HTML' }))
    expect(exportBatchFile).toHaveBeenCalledWith('batch-1', {
      fmt: 'html', corrections: false, review_lists: ['second'],
    })
  })
})
