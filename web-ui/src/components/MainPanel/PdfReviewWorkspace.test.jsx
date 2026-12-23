import { act, fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

const viewer = vi.hoisted(() => ({ props: null }))
vi.mock('./DocumentViewer', () => ({ default: props => { viewer.props = props; return <div>Document</div> } }))
vi.mock('./CorrectionsView', () => ({ default: ({ focusReferenceKey }) => <div>Corrections for {focusReferenceKey}</div> }))

import PdfReviewWorkspace from './PdfReviewWorkspace'

const refs = [
  { ref_uid: 'a', index: 1, title: 'First', status: 'verified', citation_contexts: [{ sentence: 'Seen once in the text.' }, { sentence: 'Seen twice in the text.' }] },
  { index: 2, title: 'Legacy title', status: 'error', errors: [{ error_type: 'doi' }], citation_contexts: [{ sentence: 'Legacy passage.' }] },
]

describe('PdfReviewWorkspace', () => {
  it('orders by printed number or original position and keeps duplicate identities and passage targets', () => {
    const references = [
      { ref_uid: 'ten', entry_number: '10', title: 'Ten', citation_context: 'Passage ten.' },
      { ref_uid: 'pos', index: 99, title: 'Fallback', citation_context: 'Fallback passage.' },
      { ref_uid: 'two', entry_number: 14, extraction_provenance: { entry_number: 2 }, title: 'Printed two', citation_context: 'Passage two.' },
      { ref_uid: 'one', entry_number: 1, title: 'One', citation_context: 'Passage one.' },
    ]
    render(<PdfReviewWorkspace checkId={7} references={references} />)
    const buttons = [...screen.getByRole('group', { name: 'Reference status raster' }).querySelectorAll('button')]
    expect(buttons.map(button => button.getAttribute('aria-label').split(': ')[1].split(' — ')[0]))
      .toEqual(['One', 'Fallback', 'Printed two', 'Ten'])
    fireEvent.click(buttons[2])
    expect(viewer.props.spans[viewer.props.focusSpanIndex]).toMatchObject({ refId: 'uid:two', quote: 'Passage two.' })
  })

  it('explains passages that cannot be highlighted', () => {
    render(<PdfReviewWorkspace checkId={7} references={refs} />)
    act(() => viewer.props.onPassageStatus(['missing', 'ambiguous', 'found']))
    expect(screen.getByText('Not found in the document text.')).toBeVisible()
    expect(screen.getByText(/Appears several times/)).toBeVisible()
    const find = screen.getByRole('button', { name: 'Find passage 1 in document' })
    fireEvent.click(find)
    expect(find).toHaveAttribute('aria-pressed', 'false')
    expect(find).toHaveAccessibleDescription('Not found in the document text.')
  })

  it('keeps a legacy reference selected when a fix changes its title', () => {
    const view = render(<PdfReviewWorkspace checkId={7} references={refs} />)
    fireEvent.click(screen.getByRole('button', { name: /^Reference 2 \(list position\): Legacy title/ }))
    expect(screen.getByRole('heading', { name: 'Reference [2]: Legacy title' })).toBeVisible()
    view.rerender(<PdfReviewWorkspace checkId={7} references={[refs[0], { ...refs[1], title: 'Corrected title', errors: [] }]} />)
    expect(screen.getByRole('heading', { name: 'Reference [2]: Corrected title' })).toBeVisible()
  })
})
