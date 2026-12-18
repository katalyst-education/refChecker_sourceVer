import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import CitationViewerHost from './CitationViewerHost'
import { useDocViewerStore } from '../../stores/useDocViewerStore'

vi.mock('../MainPanel/DocumentViewer', () => ({
  default: ({ checkId, spans, onClose }) => (
    <div role="dialog" aria-label={'Document of check ' + checkId}>
      {spans[0]?.quote}
      <button type="button" onClick={onClose}>Close</button>
    </div>
  ),
}))

const request = (checkId, text) => act(() => useDocViewerStore.getState().requestCitation({ text, checkId, refId: 'uid:r1' }))
const host = checkId => <CitationViewerHost checkId={checkId} sourceType="file" paperSource="" />
const viewer = () => screen.queryByRole('dialog')

afterEach(() => useDocViewerStore.getState().clearCitation())

describe('CitationViewerHost', () => {
  it('opens the document for a citation requested in its own check', () => {
    render(host(5))
    request(5, 'Cited passage of check five')

    expect(screen.getByRole('dialog', { name: 'Document of check 5' })).toHaveTextContent('Cited passage of check five')
  })

  it('does not open a citation of the previous check when the next check is opened', () => {
    const view = render(<div key="5">{host(5)}</div>)
    request(5, 'Cited passage of check five')
    view.rerender(<div key="6">{host(6)}</div>)

    expect(viewer()).toBeNull()
    expect(useDocViewerStore.getState().citation).toBeNull()
  })

  it('ignores a citation requested for another check', () => {
    render(host(6))
    request(5, 'Cited passage of check five')

    expect(viewer()).toBeNull()
  })

  it('clears only its own request, on close and when its check is left', () => {
    const view = render(host(5))
    request(5, 'Cited passage of check five')
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(viewer()).toBeNull()
    expect(useDocViewerStore.getState().citation).toBeNull()

    request(6, 'Cited passage of check six')
    view.unmount()
    expect(useDocViewerStore.getState().citation).toMatchObject({ checkId: 6, text: 'Cited passage of check six' })
  })
})
