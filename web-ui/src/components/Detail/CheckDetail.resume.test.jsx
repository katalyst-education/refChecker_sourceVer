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

  it.each([
    ['the scan reported extracted references', { total_refs: 3, processed_refs: 0 }],
    ['the scan reported no totals', {}],
  ])('does not invent 0 of 0 checked when no rows were saved and %s', async (_name, stats) => {
    renderCancelled({ references: [], stats })
    const title = screen.getByRole('heading', { level: 1, name: 'cut.pdf' }).parentElement
    expect(await screen.findByText('Cancelled — no reference results saved')).toBeVisible()
    expect(title).not.toHaveTextContent(/\d+ of \d+ checked|\d+ references?|Cancelled before extraction|Counts /)
    expect(screen.getByText('The check was cancelled before any reference results were saved.')).toBeVisible()
    expect(screen.queryByText(/before any references were extracted/)).not.toBeInTheDocument()
  })

  it('keeps No references found for a completed check without references', async () => {
    renderCancelled({ references: [], stats: { total_refs: 0, processed_refs: 0 }, status: 'completed' })
    const title = screen.getByRole('heading', { level: 1, name: 'cut.pdf' }).parentElement
    expect(await screen.findByText('No references were found in this document.')).toBeVisible()
    expect(title).toHaveTextContent('0 references')
    expect(title).not.toHaveTextContent(/Cancelled/)
  })

  it('keeps the checked count of a cancelled check that saved rows', async () => {
    renderCancelled()
    const title = screen.getByRole('heading', { level: 1, name: 'cut.pdf' }).parentElement
    expect(title).toHaveTextContent('Cancelled — 1 of 3 checked · 3 references: 1 verified')
    expect(screen.queryByText(/no reference results saved/)).not.toBeInTheDocument()
    await screen.findByRole('button', { name: 'Re-check open references (2)' })
  })

  it('offers the references the check never checked as open and continues in the same check', async () => {
    startReferenceReextraction.mockResolvedValue({ data: {
      operation_id: 'continue-1', session_id: 's-1', check_id: 42,
      reference_key: 'check:reextract-errors', operation_type: 'reextract-errors', status: 'queued',
    } })
    renderCancelled()
    expect(screen.getByRole('heading', { level: 1, name: 'cut.pdf' }).parentElement).toHaveTextContent('Cancelled — 1 of 3 checked')
    expect(screen.getByText('Counts entries in this check’s reference list, not in-text citations or distinct works.')).toBeVisible()
    expect(screen.queryByText(/reference occurrences/i)).not.toBeInTheDocument()
    const open = await screen.findByRole('button', { name: 'Re-check open references (2)' })
    await waitFor(() => expect(open).toBeEnabled())
    fireEvent.click(open)
    await waitFor(() => expect(startReferenceReextraction).toHaveBeenCalledWith(42, {}))
    expect(await screen.findByRole('button', { name: 'Re-checking open references…' })).toBeDisabled()
  })

  it('does not count the references a check stopped by an error left pending', async () => {
    renderCancelled({ isComplete: false, status: 'error' })
    expect(await screen.findByRole('button', { name: 'Re-check open references (0)' })).toBeDisabled()
  })
})
