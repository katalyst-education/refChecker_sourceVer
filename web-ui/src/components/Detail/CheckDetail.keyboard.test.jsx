import { fireEvent, render, screen, within } from '@testing-library/react'
import CheckDetail from './CheckDetail'
import { detailReferences } from '../../spikes/detail-fixture.mjs'

const actions = vi.hoisted(() => ({ current: null }))

vi.mock('./useDetailActions', () => ({ default: () => actions.current }))
vi.mock('../../hooks/useCancelCheck', () => ({ default: () => ({ canCancel: false, cancel: vi.fn() }) }))
vi.mock('../../hooks/useReferenceListMutations', () => ({
  default: () => ({ busy: false, error: '', setError: () => {}, run: async () => ({ ok: true }) }),
}))
vi.mock('../../hooks/useReferenceReextraction', () => ({
  default: () => ({ count: 0, active: false, starting: false, recovering: false, recoveryError: null, start: () => {} }),
}))
vi.mock('../MainPanel/ReferenceReextractionButton', () => ({ ReextractionFeedback: () => null }))
vi.mock('./CitationViewerHost', () => ({ default: () => null }))
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))

function setup({ lists = [] } = {}) {
  const references = detailReferences()
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn(),
      handleEditMetadata: vi.fn(), isReverifying: () => false },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={40} references={references} stats={{ total_refs: references.length, processed_refs: references.length }}
      isComplete inProgress={false} lists={lists} fileName="paper.pdf" sourceType="file" paperSource={null}
      canReviewDocument={false} notices={null} legacy={{}} />,
  )
}

const side = () => screen.getByRole('complementary', { name: 'References overview' })
const square = number => within(side()).getByRole('button', { name: new RegExp('^Reference ' + number + ':') })
const card = () => screen.queryByRole('article')
const press = (target, key) => fireEvent.keyDown(target, { key })

describe('CheckDetail keyboard: Escape closes the reference card (B32)', () => {
  it('closes the card opened from a grid square while focus stays on that square', () => {
    setup()
    fireEvent.click(square(2))
    square(2).focus()
    expect(card()).toBeInTheDocument()
    press(square(2), 'Escape')
    expect(card()).not.toBeInTheDocument()
    expect(square(2)).toHaveFocus()
    expect(square(2)).toHaveAttribute('aria-pressed', 'false')
  })

  it('returns focus to the triggering grid square when Escape is pressed inside the card', () => {
    setup()
    fireEvent.click(square(3))
    const close = within(card()).getByRole('button', { name: 'Close reference card' })
    close.focus()
    press(close, 'Escape')
    expect(card()).not.toBeInTheDocument()
    expect(square(3)).toHaveFocus()
  })

  it('returns focus to the bibliography entry if the triggering square is disabled', () => {
    setup()
    fireEvent.click(square(3))
    square(3).disabled = true
    const close = within(card()).getByRole('button', { name: 'Close reference card' })
    close.focus()
    press(close, 'Escape')
    expect(card()).not.toBeInTheDocument()
    expect(document.activeElement).toHaveClass('sv-entry__text')
  })

  it('returns focus to the grid square also for the card close button', () => {
    setup()
    fireEvent.click(square(3))
    fireEvent.click(within(card()).getByRole('button', { name: 'Close reference card' }))
    expect(square(3)).toHaveFocus()
  })

  it('lets a popover inside the card own Escape: only the popover closes', () => {
    setup({ lists: [{ id: 'l1', name: 'Reading list' }] })
    fireEvent.click(square(2))
    fireEvent.click(within(card()).getByRole('button', { name: 'Save to list' }))
    const popover = screen.getByRole('dialog', { name: 'Save to list' })
    press(within(popover).getAllByRole('button')[0], 'Escape')
    expect(screen.queryByRole('dialog', { name: 'Save to list' })).not.toBeInTheDocument()
    expect(card()).toBeInTheDocument()
  })

  it('does not close an open reference editor from the grid', () => {
    setup()
    fireEvent.click(square(2))
    fireEvent.click(screen.getByRole('region', { name: 'Document' }).querySelector('[aria-label="Edit original text"]'))
    expect(document.querySelector('form.sv-edit')).toBeInTheDocument()
    square(2).focus()
    press(square(2), 'Escape')
    expect(document.querySelector('form.sv-edit')).toBeInTheDocument()
  })

  it('ignores Escape that another handler already consumed', () => {
    setup()
    fireEvent.click(square(2))
    square(2).focus()
    const event = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })
    event.preventDefault()
    square(2).dispatchEvent(event)
    expect(card()).toBeInTheDocument()
  })
})

describe('CheckDetail keyboard: the reference grid is one tab stop with arrow keys (B32/V6)', () => {
  const COLUMNS = 6
  let rect
  beforeEach(() => {
    // jsdom has no layout: lay the grid items out in rows of six.
    rect = vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function () {
      const item = this.closest?.('.sv-grid > li')
      if (!item) return { top: 0, left: 0, bottom: 0, right: 0, width: 0, height: 0 }
      const index = [...item.parentElement.children].indexOf(item)
      const top = Math.floor(index / COLUMNS) * 30
      const left = (index % COLUMNS) * 30
      return { top, left, bottom: top + 28, right: left + 28, width: 28, height: 28 }
    })
  })
  afterEach(() => rect.mockRestore())

  const cells = () => [...within(side()).getByRole('list', { name: 'References by status' }).querySelectorAll('button')]
  const tabStops = () => cells().filter(cell => cell.tabIndex === 0)

  it('has exactly one tab stop, on the selected square', () => {
    setup()
    expect(tabStops()).toEqual([square(1)])
    expect(cells().filter(cell => cell.tabIndex === -1)).toHaveLength(cells().length - 1)
  })

  it('moves focus with the arrow keys by the column layout, and Home/End, without opening cards', () => {
    setup()
    const all = cells()
    all[0].focus()
    press(all[0], 'ArrowRight')
    expect(all[1]).toHaveFocus()
    expect(tabStops()).toEqual([all[1]])
    press(all[1], 'ArrowLeft')
    expect(all[0]).toHaveFocus()
    press(all[0], 'ArrowDown')
    expect(all[COLUMNS]).toHaveFocus()
    press(all[COLUMNS], 'ArrowUp')
    expect(all[0]).toHaveFocus()
    press(all[0], 'ArrowUp')
    expect(all[0]).toHaveFocus()
    press(all[0], 'End')
    expect(all[all.length - 1]).toHaveFocus()
    press(all[all.length - 1], 'Home')
    expect(all[0]).toHaveFocus()
    // Moving focus does not select: the card of [1] stays open.
    expect(square(1)).toHaveAttribute('aria-pressed', 'true')
    expect(all[1]).toHaveAttribute('aria-pressed', 'false')
  })

  it('skips squares dimmed by the status filter', () => {
    setup()
    fireEvent.click(within(side()).getByRole('button', { name: /^Warning/ }))
    const enabled = cells().filter(cell => !cell.disabled)
    expect(enabled.length).toBeGreaterThan(1)
    expect(tabStops()).toHaveLength(1)
    expect(tabStops()[0].disabled).toBe(false)
    enabled[0].focus()
    press(enabled[0], 'ArrowRight')
    expect(enabled[1]).toHaveFocus()
    press(enabled[1], 'End')
    expect(enabled[enabled.length - 1]).toHaveFocus()
  })
})
