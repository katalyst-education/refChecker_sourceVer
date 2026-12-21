import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import CheckDetail from './CheckDetail'
import { useReferenceSearchStore } from '../../stores/useReferenceSearchStore'
import { getReferenceReextractions, startReferenceReextraction } from '../../utils/api'
import { detailReferences } from '../../spikes/detail-fixture.mjs'

const actions = vi.hoisted(() => ({ current: null }))
vi.mock('./useDetailActions', () => ({ default: () => actions.current }))
vi.mock('../../hooks/useCancelCheck', () => ({ default: () => ({ canCancel: false, cancel: () => {} }) }))
vi.mock('../../hooks/useReferenceListMutations', () => ({
  default: () => ({ busy: false, error: '', setError: () => {}, run: async () => ({ ok: true }) }),
}))
vi.mock('./CitationViewerHost', () => ({ default: () => null }))
vi.mock('../Modals/ShareModal', () => ({ default: () => null }))
vi.mock('../../utils/api', async importOriginal => ({
  ...(await importOriginal()), getReferenceReextractions: vi.fn(), startReferenceReextraction: vi.fn(),
}))

// The scan was cancelled after its first reference; the others were never checked.
function renderCancelled(props) {
  const [checked, ...others] = detailReferences().slice(0, 3)
  const references = [{ ...checked, status: 'verified', errors: [], warnings: [] },
    ...others.map(reference => ({ ...reference, status: 'pending', errors: [], warnings: [] }))]
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={42} references={references} stats={{ total_refs: 3, processed_refs: 1 }} isComplete inProgress={false}
      lists={[]} fileName="cut.pdf" sourceType="file" paperSource={null} canReviewDocument={false} notices={null} legacy={{}}
      status="cancelled" {...props} />,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  useReferenceSearchStore.setState({ operations: {} })
  getReferenceReextractions.mockResolvedValue({ data: { operations: [] } })
})

describe('CheckDetail: continuing a cancelled check', () => {
  it('names a cancellation before extraction without reporting 0 of 0 checked', async () => {
    renderCancelled({ references: [], stats: { total_refs: 0, processed_refs: 0 } })
    expect(await screen.findByText('Cancelled before extraction')).toBeVisible()
    expect(screen.queryByText(/0 of 0 checked/)).not.toBeInTheDocument()
  })

  it('offers the references the check never checked as open and continues in the same check', async () => {
    startReferenceReextraction.mockResolvedValue({ data: {
      operation_id: 'continue-1', session_id: 's-1', check_id: 42,
      reference_key: 'check:reextract-errors', operation_type: 'reextract-errors', status: 'queued',
    } })
    renderCancelled()
    expect(screen.getByRole('heading', { level: 1, name: 'cut.pdf' }).parentElement).toHaveTextContent('Cancelled — 1 of 3 checked')
    expect(screen.getByText(/reference occurrences in this check, not distinct works/i)).toBeVisible()
    const open = await screen.findByRole('button', { name: 'Re-check open references (2)' })
    await waitFor(() => expect(open).toBeEnabled())
    fireEvent.click(open)
    await waitFor(() => expect(startReferenceReextraction).toHaveBeenCalledWith(42))
    expect(await screen.findByRole('button', { name: 'Re-checking open references…' })).toBeDisabled()
  })

  it('does not count the references a check stopped by an error left pending', async () => {
    renderCancelled({ isComplete: false, status: 'error' })
    expect(await screen.findByRole('button', { name: 'Re-check open references (0)' })).toBeDisabled()
  })
})
