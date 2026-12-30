import { fireEvent, render, screen, within } from '@testing-library/react'
import CheckDetail from './CheckDetail'
import { detailReferences } from '../../spikes/detail-fixture.mjs'

const actions = vi.hoisted(() => ({ current: null }))
vi.mock('./useDetailActions', () => ({ default: () => actions.current }))
vi.mock('../../hooks/useCancelCheck', () => ({ default: () => ({ canCancel: false, cancel: () => {} }) }))
vi.mock('../../hooks/useReferenceListMutations', () => ({
  default: () => ({ busy: false, error: '', setError: () => {}, run: async () => ({ ok: true }) }),
}))
vi.mock('../../hooks/useReferenceReextraction', () => ({
  default: () => ({ count: 0, active: false, starting: false, recovering: false, recoveryError: null, start: () => {} }),
}))
vi.mock('../MainPanel/ReferenceReextractionButton', () => ({ ReextractionFeedback: () => null }))
vi.mock('./CitationViewerHost', () => ({ default: () => null }))
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))

function detailProps() {
  const all = detailReferences()
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  return {
    checkId: 40, references: all, stats: { total_refs: all.length, processed_refs: all.length }, isComplete: true,
    inProgress: false, loading: false, lists: [], fileName: 'paper.pdf', sourceType: 'file', paperSource: null,
    canReviewDocument: false, notices: null, legacy: {}, status: 'completed',
  }
}
const paper = () => screen.getByRole('region', { name: 'Document' })
const side = () => screen.getByRole('complementary', { name: 'References overview' })
const entry = number => within(paper()).getByRole('button', { name: new RegExp('^\\[' + number + '\\] ') })

// E2E reference_context.spec.js:234 at 1440px: the row is barely visible at the
// top of the pane, so the desktop context stacked above its card stays off-screen.
describe('CheckDetail (desktop): picking a row near the pane top from the overview', () => {
  it('reveals room above the row for the citing passages', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<CheckDetail {...detailProps()} />)
      entry(17).getBoundingClientRect = () => new DOMRect(0, 4, 320, 24)
      fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
      expect(screen.getByRole('list', { name: 'In-text citations of reference 17' })).toBeInTheDocument()
      expect(scrollIntoView.mock.contexts).toContain(entry(17))
    } finally {
      delete Element.prototype.scrollIntoView
    }
  })

  it('leaves a row with enough room above it, and a repeated pick, in place', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<CheckDetail {...detailProps()} />)
      entry(17).getBoundingClientRect = () => new DOMRect(0, 400, 320, 24)
      const square = within(side()).getByRole('button', { name: /^Reference 17:/ })
      fireEvent.click(square)
      expect(scrollIntoView).not.toHaveBeenCalled()
      entry(17).getBoundingClientRect = () => new DOMRect(0, 4, 320, 24)
      fireEvent.click(square)
      expect(scrollIntoView).not.toHaveBeenCalled()
    } finally {
      delete Element.prototype.scrollIntoView
    }
  })
})
