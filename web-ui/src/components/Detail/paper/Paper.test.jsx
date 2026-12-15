import { fireEvent, render, screen, within } from '@testing-library/react'
import { useRef, useState } from 'react'
import { buildDetailRows, matchesView } from '../detailModel'
import Paper from './Paper'

const references = Array.from({ length: 20 }, (_, i) => ({
  ref_uid: 'ref-' + i,
  entry_number: i + 1,
  title: 'Citation ' + (i + 1),
  status: i < 17 ? 'verified' : 'pending',
  review_list: i % 2 === 0 ? 'chosen' : undefined,
}))

function PaperView({ inProgress = false, view = {} }) {
  const [expandAll, setExpandAll] = useState(false)
  const allRows = buildDetailRows(references, { isComplete: !inProgress })
  const rows = allRows.filter(row => matchesView(row, view))
  return <Paper rows={rows} allRows={allRows} view={view} format="ieee"
    entryRefs={useRef({})} selectedContextRef={useRef(null)} inProgress={inProgress}
    checkStatus={inProgress ? 'in_progress' : 'completed'}
    expandAll={expandAll} onExpand={() => setExpandAll(true)} />
}

const paper = () => within(screen.getByRole('region', { name: 'Document' }))
const shownNumbers = () => paper().getAllByRole('button', { name: /^\[\d+\] / })
  .map(button => Number(button.textContent.match(/^\[(\d+)\]/)[1]))
const allNumbers = references.map(ref => ref.entry_number)

describe('Paper bibliography', () => {
  it('shows all references in document order without expanding when the check finishes', () => {
    const { rerender } = render(<PaperView inProgress />)
    expect(shownNumbers()).not.toEqual(allNumbers)
    const first = paper().getByRole('button', { name: /^\[1\] / })
    first.focus()

    rerender(<PaperView />)

    expect(shownNumbers()).toEqual(allNumbers)
    expect(paper().queryByRole('button', { name: /more references/ })).not.toBeInTheDocument()
    expect(first).toHaveFocus()
  })

  it('preserves keyboard position when a focused gap is revealed by completion', () => {
    const { rerender } = render(<PaperView inProgress />)
    const show = paper().getByRole('button', { name: /^Show 15 more references/ })
    show.focus()
    expect(show).toHaveFocus()

    rerender(<PaperView />)

    expect(paper().getByRole('button', { name: /^\[2\] / })).toHaveFocus()
  })

  it('offers a visible, named button in a running check and focuses the first revealed reference', () => {
    render(<PaperView inProgress />)
    const show = paper().getByRole('button', { name: /^Show 15 more references/ })
    expect(show).toBeVisible()
    expect(show).toHaveTextContent('Show 15 more references')
    expect(shownNumbers()).toEqual([1, 17, 18, 19, 20])
    expect(paper().getByRole('status')).toHaveTextContent('References 18 to 20 are still being checked')

    show.focus()
    fireEvent.click(show)

    expect(shownNumbers()).toEqual(allNumbers)
    expect(paper().getByRole('button', { name: /^\[2\] / })).toHaveFocus()
    expect(paper().queryByRole('button', { name: /more references/ })).not.toBeInTheDocument()
  })

  it.each([
    ['status filter', { status: 'verified' }, allNumbers.slice(0, 17)],
    ['list tab', { listId: 'chosen' }, allNumbers.filter(n => n % 2 === 1)],
  ])('shows only the full %s scope even while running', (_name, view, expected) => {
    render(<PaperView inProgress view={view} />)
    expect(shownNumbers()).toEqual(expected)
    expect(paper().queryByRole('button', { name: /more references/ })).not.toBeInTheDocument()
  })
})
