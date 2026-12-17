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
