import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import DocumentViewer, { CITE_FOCUS_ZOOM } from './DocumentViewer'

// NativePdfViewer pulls in pdfjs + the worker; stub it so the test isolates the
// R12 zoom logic in DocumentViewer. The stub renders the `zoom` prop it was
// handed so the test can assert the deterministic focus zoom.
vi.mock('./NativePdfViewer', () => ({
  default: ({ zoom }) => <div data-testid="pdf-zoom">{String(zoom)}</div>,
}))

const getPaperTextMock = vi.fn()

// Keep the text-fallback path quiet; the PDF stub is what we assert on.
vi.mock('../../utils/api', () => ({
  getPaperText: (...args) => getPaperTextMock(...args),
}))

vi.mock('../../utils/tauriBridge', () => ({
  isTauri: () => false,
  openExternal: vi.fn(),
}))

const zoomShown = () => Number(screen.getByTestId('pdf-zoom').textContent)

beforeEach(() => {
  getPaperTextMock.mockReset()
  getPaperTextMock.mockResolvedValue({ data: { text: '', available: false } })
})

// R12 (S7) — opening a citation must ALWAYS land at the deterministic focus
// zoom regardless of prior zoom/open, and re-targeting while open must reset
// back to it (the viewer stays mounted as the user moves card→card).
describe('DocumentViewer focus zoom (R12)', () => {
  const spans = [
    { quote: 'The method outperforms the baseline by a wide margin in every run.', status: 'verified', refId: '4' },
  ]

  it('opens a focused citation at fit-width (CITE_FOCUS_ZOOM = 1) so the page is not over-zoomed', () => {
    render(<DocumentViewer checkId={1} spans={spans} focusSpanIndex={0} onClose={vi.fn()} />)
    // A focused citation must fit the modal width — centering on the highlight
    // handles focus, so we never open zoomed past fit-width (which clipped the
    // page horizontally in a two-column paper).
    expect(CITE_FOCUS_ZOOM).toBe(1)
    expect(zoomShown()).toBe(CITE_FOCUS_ZOOM)
  })

  it('opens at fit-width (1) when there is no focused passage', () => {
    render(<DocumentViewer checkId={1} spans={spans} focusSpanIndex={null} onClose={vi.fn()} />)
    expect(zoomShown()).toBe(1)
  })

  it('resets zoom to CITE_FOCUS_ZOOM when the citation target changes', () => {
    const { rerender } = render(
      <DocumentViewer checkId={1} spans={spans} focusSpanIndex={0} onClose={vi.fn()} />,
    )
    expect(zoomShown()).toBe(CITE_FOCUS_ZOOM)

    // Simulate the user zooming out manually via the header control.
    fireEvent.click(screen.getByTitle('Zoom out (−)'))
    expect(zoomShown()).toBeLessThan(CITE_FOCUS_ZOOM)

    // Re-target to a DIFFERENT citation (new focused-span quote): zoom must snap
    // back to the deterministic focus zoom, not inherit the stale value.
    const nextSpans = [
      { quote: 'A completely different cited sentence with its own distinct content here.', status: 'error', refId: '9' },
    ]
    rerender(<DocumentViewer checkId={1} spans={nextSpans} focusSpanIndex={0} onClose={vi.fn()} />)
    expect(zoomShown()).toBe(CITE_FOCUS_ZOOM)
  })

  it('opens DOCX/file non-PDF sources directly in text mode', async () => {
    getPaperTextMock.mockResolvedValueOnce({
      data: { text: 'Recovered DOCX text is visible here.', available: true },
    })

    render(
      <DocumentViewer
        checkId={2}
        spans={[]}
        focusSpanIndex={null}
        sourceType="file"
        paperSource="C:\\uploads\\paper.docx.txt"
        onClose={vi.fn()}
      />,
    )

    expect(screen.queryByTestId('pdf-zoom')).toBeNull()
    expect(await screen.findByText(/Recovered DOCX text is visible here\./)).toBeInTheDocument()
  })
})

it('asks for a lost pasted text instead of a new run that could not read it', async () => {
  render(<DocumentViewer checkId={5} sourceType="text" onClose={vi.fn()} />)
  expect(await screen.findByText(/pasted text of this check is no longer stored\. Paste the text again in a new check/)).toBeInTheDocument()
  expect(screen.queryByText(/Re-run the check/)).toBeNull()
})

it('does not highlight a repeated citation passage at an arbitrary location', async () => {
  const quote = 'A repeated passage can have more than one anchor.'
  getPaperTextMock.mockResolvedValueOnce({ data: { text: quote + ' Then: ' + quote, available: true } })
  const { container } = render(
    <DocumentViewer checkId={3} sourceType="text" spans={[{ quote }]} onClose={vi.fn()} />,
  )
  expect(await screen.findByText(/0 of 1 located.*1 ambiguous/)).toBeInTheDocument()
  expect(container.querySelector('mark[id^="docmark-"]')).toBeNull()
})

it('highlights a two-sided clip in extracted text with a PDF line break', async () => {
  const passage = 'the method was estab- lished in earlier work'
  const sentence = '…the method was established in earlier work…'
  getPaperTextMock.mockResolvedValueOnce({ data: { text: 'Here ' + passage + ' by another team.', available: true } })
  render(<DocumentViewer checkId={4} sourceType="text" spans={[{ quote: sentence }]} onClose={vi.fn()} />)
  expect(await screen.findByText(passage, { selector: 'mark' })).toBeInTheDocument()
})

it('highlights and focuses a unique sentence even when context has truncation gaps', async () => {
  const sentence = 'The cited method improves accuracy [1].'
  const before = 'Previous sentence beginning ' + 'x'.repeat(132)
  const after = 'Next sentence starts here.'
  const scroll = vi.fn()
  const originalScroll = HTMLElement.prototype.scrollIntoView
  HTMLElement.prototype.scrollIntoView = scroll
  try {
    getPaperTextMock.mockResolvedValueOnce({ data: { text: before + ' … end of previous sentence. ' + sentence + ' ' + after, available: true } })
    render(<DocumentViewer checkId={4} sourceType="text" focusSpanIndex={0} spans={[
      { quote: [before, sentence, after].join(' '), citationContext: { sentence, before, after } },
    ]} onClose={vi.fn()} />)
    expect(await screen.findByText(sentence, { selector: 'mark' })).toHaveAttribute('id', 'docmark-0')
    await waitFor(() => expect(scroll).toHaveBeenCalledWith({ behavior: 'smooth', block: 'center' }))
  } finally {
    HTMLElement.prototype.scrollIntoView = originalScroll
  }
})
