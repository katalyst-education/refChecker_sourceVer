import { createRef } from 'react'
import { fireEvent, render, screen, within } from '@testing-library/react'
import { INITIAL_CONTEXTS, contextReference } from '../detailModel'
import PaperBody from './PaperBody'

const context = (n, extra = {}) => ({ sentence: 'Sentence ' + n + ' cites [' + n + '].', marker: '[' + n + ']', ...extra })

function row(id, number, { status = 'warning', contexts = [], listId = null, legacy } = {}) {
  return {
    id, status, listId, position: number - 1,
    label: { gridName: 'Reference ' + number, entry: '[' + number + ']', sourceNumber: number },
    ref: { citation_contexts: contexts, ...(legacy && { citation_context: legacy }) },
  }
}

const many = (number, count) => Array.from({ length: count }, (_, i) => ({
  sentence: 'Use ' + (i + 1) + ' of reference ' + number + ' [' + number + '].', marker: '[' + number + ']',
}))

const noView = { status: null, listId: null }

function renderBody(props) {
  const all = { rows: [], selectedId: undefined, view: noView, onSelect: () => {}, selectedContextRef: createRef(), ...props }
  const utils = render(<PaperBody {...all} />)
  return { ...utils, rerenderWith: next => utils.rerender(<PaperBody {...all} {...next} />) }
}

const items = () => screen.queryAllByRole('listitem')

describe('PaperBody reference-scoped contexts', () => {
  it('shows the first reference by default', () => {
    renderBody({ rows: [row('a', 1, { contexts: [context(1)] }), row('b', 2, { contexts: [context(2)] })] })
    expect(screen.getByRole('list', { name: 'In-text citations of reference 1' })).toBeInTheDocument()
    expect(items()).toHaveLength(1)
    expect(items()[0]).toHaveTextContent('Sentence 1 cites [1].')
    expect(screen.queryByText(/Sentence 2/)).not.toBeInTheDocument()
  })

  it('falls back to the first reference with citations when the first has none', () => {
    const rows = [row('a', 1), row('b', 2), row('c', 3, { contexts: [context(3)] }), row('d', 4, { contexts: [context(4)] })]
    renderBody({ rows })
    expect(items()).toHaveLength(1)
    expect(items()[0]).toHaveTextContent('Sentence 3 cites [3].')
  })

  it('renders nothing when no reference was located in the text', () => {
    const { container } = renderBody({ rows: [row('a', 1), row('b', 2)] })
    expect(container).toBeEmptyDOMElement()
  })

  it('renders nothing for a selected reference without citations instead of another reference', () => {
    const { container } = renderBody({ rows: [row('a', 1, { contexts: [context(1)] }), row('b', 2)], selectedId: 'b' })
    expect(container).toBeEmptyDOMElement()
  })

  it('replaces the display when another reference is selected', () => {
    const rows = [row('a', 1, { contexts: [context(1)] }), row('b', 2, { contexts: [context(2), { sentence: 'Again [2].', marker: '[2]' }] })]
    const { rerenderWith } = renderBody({ rows })
    expect(items()[0]).toHaveTextContent('Sentence 1')
    rerenderWith({ selectedId: 'b' })
    expect(screen.queryByText(/Sentence 1/)).not.toBeInTheDocument()
    expect(items().map(item => item.textContent)).toEqual(['Sentence 2 cites [2].', 'Again [2].'])
    expect(screen.getAllByRole('button', { name: 'Open reference 2' })[0]).toHaveClass('is-emphasized')
  })

  it('shows four contexts, loads the rest on demand and resets to four on selection change', () => {
    const rows = [row('a', 1, { contexts: many(1, 7) }), row('b', 2, { contexts: many(2, 6) })]
    const { rerenderWith } = renderBody({ rows, selectedId: 'a' })
    expect(items()).toHaveLength(INITIAL_CONTEXTS)
    fireEvent.click(screen.getByRole('button', { name: 'Show more (3)' }))
    expect(items()).toHaveLength(7)
    expect(screen.queryByRole('button', { name: /Show more/ })).not.toBeInTheDocument()

    rerenderWith({ selectedId: 'b' })
    expect(items()).toHaveLength(INITIAL_CONTEXTS)
    expect(items()[0]).toHaveTextContent('Use 1 of reference 2')
    expect(screen.getByRole('button', { name: 'Show more (2)' })).toBeInTheDocument()

    rerenderWith({ selectedId: 'a' })
    expect(items()).toHaveLength(INITIAL_CONTEXTS)
  })

  it('offers no "Show more" for four or fewer contexts', () => {
    renderBody({ rows: [row('a', 1, { contexts: many(1, 4) })] })
    expect(items()).toHaveLength(4)
    expect(screen.queryByRole('button', { name: /Show more/ })).not.toBeInTheDocument()
  })

  it('wraps the citing sentence with muted neighbour sentences and a marker chip', () => {
    const onSelect = vi.fn()
    renderBody({ onSelect, rows: [row('a', 1, { contexts: [context(1, { before: 'Earlier text.', after: 'Later text.' })] })] })
    const [item] = items()
    expect(item).toHaveTextContent('Earlier text. Sentence 1 cites [1]. Later text.')
    const muted = item.querySelectorAll('.sv-paper__context-neighbour')
    expect([...muted].map(node => node.textContent)).toEqual(['Earlier text.', 'Later text.'])
    const chip = within(item).getByRole('button', { name: 'Open reference 1' })
    expect(chip).toHaveTextContent('[1]')
    expect(chip).not.toHaveClass('is-emphasized')
    fireEvent.click(chip)
    expect(onSelect).toHaveBeenCalledWith('a')
  })

  it('leaves out empty or blank neighbours and still renders legacy contexts', () => {
    const rows = [
      row('a', 1, { contexts: [context(1, { before: '', after: '   ' }), context(1, { before: 'Only before.' })] }),
      row('b', 2, { legacy: 'A legacy context without structured fields.' }),
    ]
    const { rerenderWith } = renderBody({ rows })
    expect(items()[0].querySelectorAll('.sv-paper__context-neighbour')).toHaveLength(0)
    expect(items()[0].textContent).toBe('Sentence 1 cites [1].')
    expect(items()[1].textContent).toBe('Only before. Sentence 1 cites [1].')

    rerenderWith({ selectedId: 'b' })
    expect(items()).toHaveLength(1)
    expect(items()[0].textContent).toBe('A legacy context without structured fields.')
    expect(items()[0].querySelector('.sv-paper__context-selected')).not.toBeNull()
  })

  it('anchors the selected contexts for scrolling, but not a default reference', () => {
    const ref = createRef()
    const rows = [row('a', 1, { contexts: [context(1)] }), row('b', 2, { contexts: [context(2)] })]
    const { rerenderWith } = renderBody({ rows, selectedContextRef: ref })
    expect(ref.current).toBeNull()
    rerenderWith({ selectedId: 'b', selectedContextRef: ref })
    expect(ref.current).toHaveClass('sv-paper__body')
    expect(ref.current).toHaveTextContent('Sentence 2')
  })
})

describe('contextReference with filters', () => {
  const rows = [
    row('a', 1, { status: 'error', contexts: [context(1)] }),
    row('b', 2, { status: 'warning' }),
    row('c', 3, { status: 'warning', contexts: [context(3)], listId: 'L' }),
    row('d', 4, { status: 'verified', contexts: [context(4)], listId: 'L' }),
  ]

  it('takes the default from the filtered view', () => {
    expect(contextReference(rows, undefined, { status: 'warning', listId: null }).id).toBe('c')
    expect(contextReference(rows, undefined, { status: null, listId: 'L' }).id).toBe('c')
    expect(contextReference(rows, undefined, { status: 'verified', listId: null }).id).toBe('d')
  })

  it('keeps a selected reference that matches the filter, ignores one outside it', () => {
    expect(contextReference(rows, 'd', { status: null, listId: 'L' }).id).toBe('d')
    expect(contextReference(rows, 'a', { status: 'warning', listId: null }).id).toBe('c')
  })

  it('returns null for an empty view or a view without citations', () => {
    expect(contextReference(rows, undefined, { status: 'corrected', listId: null })).toBeNull()
    expect(contextReference([row('x', 1)], undefined, noView)).toBeNull()
  })
})
