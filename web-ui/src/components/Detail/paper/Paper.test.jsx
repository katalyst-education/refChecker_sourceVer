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

function PaperView({ inProgress = false, view = {}, refs = references }) {
  const [expandAll, setExpandAll] = useState(false)
  const allRows = buildDetailRows(refs, { isComplete: !inProgress })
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
  it('distinguishes live observations for a reference from availability and a lookup count', () => {
    const ref = { ...references[0], status: 'pending', scan_checking: true, scan_database_progress: { done: 1, total: 3 } }
    const other = { ...references[1], status: 'pending', scan_checking: true, scan_database_progress: { done: 0, total: 2 } }
    render(<PaperView inProgress refs={[ref, other]} />)
    expect(paper().getByText('Checking databases · 1/3 observed')).toBeVisible()
    expect(paper().getByText('Checking databases · 0/2 observed')).toBeVisible()
    // One explanation for the list, not one per row or per accessible description.
    expect(paper().getAllByText(/not an availability or lookup count/i)).toHaveLength(1)
    const entry = paper().getByRole('button', { name: /^\[1\] / })
    expect(entry).toHaveAccessibleDescription('Checking databases · 1/3 observed')
    const note = paper().getByText(/not an availability or lookup count/i)
    expect(note).toHaveTextContent('“Observed” shows how many of the sources that reported progress for this reference have finished. It is not an availability or lookup count.')
    expect(note.closest('[role="status"], [aria-live]')).toBeNull()
  })

  it('explains live observations only while a row shows them', () => {
    const waiting = { ...references[0], status: 'pending', scan_checking: true }
    render(<PaperView inProgress refs={[waiting, { ...references[1], status: 'pending' }]} />)
    expect(paper().getByText('Checking…')).toBeVisible()
    expect(paper().queryByText(/not an availability or lookup count/i)).not.toBeInTheDocument()
  })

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

  it('offers one global reveal across two gaps around a running reference', () => {
    const refs = references.map((ref, i) => ({ ...ref, status: i === 9 ? 'pending' : 'verified' }))
    render(<PaperView inProgress refs={refs} />)

    const show = paper().getByRole('button', { name: /^Show 15 more references/ })
    expect(paper().getAllByRole('button', { name: /more references/ })).toEqual([show])
    expect(shownNumbers()).toEqual([1, 9, 10, 11, 20])
    expect(paper().getByRole('status')).toHaveTextContent('Reference 10 is still being checked')
    expect(paper().getByText('8 references hidden')).toBeVisible()

    fireEvent.click(show)

    expect(shownNumbers()).toEqual(allNumbers)
    expect(paper().getByRole('button', { name: /^\[2\] / })).toHaveFocus()
    expect(paper().queryByText('8 references hidden')).not.toBeInTheDocument()
  })

  it('moves focus with the reveal button when an earlier gap opens during scanning', () => {
    const withPending = pending => references.map(ref => ({ ...ref,
      status: pending.includes(ref.entry_number) ? 'pending' : 'verified',
    }))
    const { rerender } = render(<PaperView inProgress refs={withPending([4, 8, 12])} />)
    const oldButton = paper().getByRole('button', { name: /more references; go to Reference 14$/ })
    oldButton.focus()
    expect(oldButton).toHaveFocus()

    rerender(<PaperView inProgress refs={withPending([8, 12])} />)

    const newButton = paper().getByRole('button', { name: /more references; go to Reference 2$/ })
    expect(newButton).toHaveFocus()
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
