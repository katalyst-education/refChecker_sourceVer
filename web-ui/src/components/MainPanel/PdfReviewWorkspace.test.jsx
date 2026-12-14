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
    fireEvent.click(screen.getByRole('button', { name: /^P3 — Position 3: Legacy title/ }))
    expect(screen.getByRole('heading', { name: 'Position 3: Legacy title' })).toBeVisible()
    view.rerender(<PdfReviewWorkspace checkId={7} references={[refs[0], { ...refs[1], title: 'Corrected title', errors: [] }]} />)
    expect(screen.getByRole('heading', { name: 'Position 3: Corrected title' })).toBeVisible()
  })
})
