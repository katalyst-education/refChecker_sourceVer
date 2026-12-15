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

const R4_FIRST = 'The retrieved and included papers are published as a dataset'

function setup({ removed = [], inProgress = false, canApply = () => false } = {}) {
  const all = detailReferences()
  const snapshots = removed.map(number => {
    const reference = all[number - 1]
    return { ...reference, _stashKey: reference.ref_uid, _originalPosition: number - 1 }
  })
  const references = all.filter(reference => !removed.includes(reference.entry_number))
  const handleRestoreRef = vi.fn(async () => true)
  actions.current = {
    refs: { removedRefs: snapshots, canRemoveOrRestore: true, globalBusy: null, handleRestoreRef },
    corrections: { decisions: {} },
    forRow: row => ({ canApply: canApply(row), decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={40} references={references} stats={{ total_refs: all.length, processed_refs: references.length }}
      isComplete={!inProgress} inProgress={inProgress} lists={[]} fileName="paper.pdf" sourceType="file" paperSource={null}
      canReviewDocument={false} notices={null} legacy={{}} />,
  )
  return { handleRestoreRef, snapshots }
}

const paper = () => screen.getByRole('region', { name: 'Document' })
const side = () => screen.getByRole('complementary', { name: 'References overview' })

describe('CheckDetail: removed references in the body excerpt', () => {
  it('never shows a removed reference by default, but on request from the disclosure', () => {
    setup({ removed: [4] })
    expect(within(paper()).queryByText(R4_FIRST, { exact: false })).not.toBeInTheDocument()
    expect(within(paper()).getByRole('list', { name: 'In-text citations of reference 1' })).toBeInTheDocument()

    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    const list = within(paper()).getByRole('list', { name: 'In-text citations of removed reference 4' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(within(list).getByText(R4_FIRST, { exact: false })).toBeInTheDocument()
    expect(list.querySelectorAll('.sv-chip--removed')).toHaveLength(2)
    expect(within(paper()).queryByRole('button', { name: 'Open reference 4' })).not.toBeInTheDocument()
    expect(within(side()).getByRole('button', { name: 'Show reference [4] in document' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('keeps Restore a separate control and clears the removed display after restoring', async () => {
    const { handleRestoreRef, snapshots } = setup({ removed: [4] })
    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    expect(handleRestoreRef).not.toHaveBeenCalled()
    fireEvent.click(within(side()).getByRole('button', { name: 'Restore reference [4]' }))
    expect(handleRestoreRef).toHaveBeenCalledWith(snapshots[0])
    expect(await within(paper()).findByRole('list', { name: 'In-text citations of reference 1' })).toBeInTheDocument()
  })

  it('selecting another reference replaces the removed display', () => {
    setup({ removed: [4] })
    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
    expect(within(paper()).queryByText(R4_FIRST, { exact: false })).not.toBeInTheDocument()
    expect(within(paper()).getByRole('list', { name: 'In-text citations of reference 17' })).toBeInTheDocument()
    expect(within(side()).getByRole('button', { name: 'Show reference [4] in document' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('keeps the removed display under a status filter', () => {
    setup({ removed: [4] })
    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    fireEvent.click(within(side()).getByRole('button', { name: /^Warning/ }))
    expect(within(paper()).getByRole('list', { name: 'In-text citations of removed reference 4' })).toBeInTheDocument()
  })
})

describe('CheckDetail while a check runs', () => {
  it('shows the margin-note reference in the body excerpt by default', () => {
    setup({ inProgress: true, canApply: row => row.label.sourceNumber === 17 })
    expect(within(paper()).getByRole('list', { name: 'In-text citations of reference 17' })).toBeInTheDocument()
    expect(within(paper()).getByRole('button', { name: 'Open reference 17' })).toHaveClass('is-emphasized')
  })
})
