import { act, fireEvent, render, screen, within } from '@testing-library/react'
import CheckDetail from './CheckDetail'
import { detailReferences, runningCheck } from '../../spikes/detail-fixture.mjs'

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

function setup({ all = detailReferences(), removed = [], inProgress = false, canApply = () => false } = {}) {
  const snapshots = removed.map(number => {
    const reference = all[number - 1]
    return { ...reference, _stashKey: reference.ref_uid, _originalPosition: number - 1 }
  })
  const references = all.filter(reference => !removed.includes(reference.entry_number))
  const processed = references.filter(reference => reference.status !== 'pending').length
  const handleRestoreRef = vi.fn(async () => true)
  actions.current = {
    refs: { removedRefs: snapshots, canRemoveOrRestore: true, globalBusy: null, handleRestoreRef },
    corrections: { decisions: {} },
    forRow: row => ({ canApply: canApply(row), decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={40} references={references} stats={{ total_refs: all.length, processed_refs: processed }}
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

function renderEmpty({ inProgress, statusMessage = '', status = inProgress ? 'in_progress' : 'completed' }) {
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={41} references={[]} stats={{ total_refs: 0, processed_refs: 0 }}
      isComplete={!inProgress} inProgress={inProgress} lists={[]} fileName="fresh.pdf" sourceType="file" paperSource={null}
      canReviewDocument={false} notices={null} legacy={{}} statusMessage={statusMessage} status={status} />,
  )
}

describe('CheckDetail without any reference entries', () => {
  it('says the check is starting while it runs', () => {
    renderEmpty({ inProgress: true })
    expect(within(paper()).getByText('Starting the check… References will appear here shortly.')).toBeInTheDocument()
    expect(within(paper()).queryByText(/No reference/)).not.toBeInTheDocument()
    expect(within(paper()).queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Starting the check…')
  })

  it('shows the live start phase from the backend in the title bar and the paper', () => {
    renderEmpty({ inProgress: true, statusMessage: 'Extracting references via LLM (chunk 2/5)...' })
    expect(screen.getByRole('status')).toHaveTextContent('Extracting references via LLM (chunk 2/5)…')
    expect(within(paper()).getByText('Extracting references via LLM (chunk 2/5)… References will appear here shortly.')).toBeInTheDocument()
  })

  it('keeps the generic start text for the initial started message', () => {
    renderEmpty({ inProgress: true, statusMessage: 'Check started: Initializing...' })
    expect(screen.getByRole('status')).toHaveTextContent('Starting the check…')
  })

  it('keeps the generic start text after reconnecting to a running check', () => {
    renderEmpty({ inProgress: true, statusMessage: 'Reconnected to in-progress check' })
    expect(screen.getByRole('status')).toHaveTextContent('Starting the check…')
  })

  it('does not claim an empty document when the check was cancelled or failed early', () => {
    renderEmpty({ inProgress: false, status: 'cancelled' })
    expect(within(paper()).getByText('The check was cancelled before any references were extracted.')).toBeInTheDocument()
    expect(within(paper()).queryByText(/No references were found/)).not.toBeInTheDocument()
  })

  it('names an error that stopped the check before extraction', () => {
    renderEmpty({ inProgress: false, status: 'error' })
    expect(within(paper()).getByText('The check stopped with an error before any references were extracted.')).toBeInTheDocument()
  })

  it('stays neutral without a known check status', () => {
    renderEmpty({ inProgress: false, status: null })
    expect(within(paper()).getByText('No reference results are available.')).toBeInTheDocument()
  })

  it('ignores a leftover status message once the check is complete', () => {
    renderEmpty({ inProgress: false, statusMessage: 'Extracting text from file...' })
    expect(within(paper()).getByText('No references were found in this document.')).toBeInTheDocument()
    expect(screen.queryByText(/Extracting text/)).not.toBeInTheDocument()
  })

  it('says no references were found once the check is complete', () => {
    renderEmpty({ inProgress: false })
    expect(within(paper()).getByText('No references were found in this document.')).toBeInTheDocument()
    expect(within(paper()).queryByText(/Starting the check/)).not.toBeInTheDocument()
  })
})

describe('CheckDetail while a check runs', () => {
  const withPending = (...numbers) => detailReferences().map(ref => numbers.includes(ref.entry_number)
    ? { ...ref, status: 'pending', errors: [], warnings: [], matched_database: null }
    : ref)
  const checkingText = () => within(paper()).getByRole('status').textContent

  it('names only reference 15 when references 16 through 36 have already finished', () => {
    setup({ all: withPending(15), inProgress: true })
    expect(checkingText()).toBe('Reference 15 is still being checked')
  })

  it('does not imply a range across checked references between pending references', () => {
    setup({ all: withPending(15, 17), inProgress: true })
    expect(checkingText()).toBe('The remaining references are still being checked')
  })

  it('does not show a range for adjacent pending rows with a gap in citation numbering', () => {
    const all = withPending(15, 17).filter(ref => ref.entry_number !== 16)
    setup({ all, inProgress: true })
    expect(checkingText()).toBe('The remaining references are still being checked')
  })

  it('uses singular copy for a single pending reference without a citation number', () => {
    const all = withPending(15).map(ref => ref.entry_number === 15 ? { ...ref, entry_number: null } : ref)
    setup({ all, inProgress: true })
    expect(checkingText()).toBe('One reference is still being checked')
  })

  it('keeps the range for a continuous pending block from 22 through 36', () => {
    setup({ all: runningCheck().results, inProgress: true })
    expect(checkingText()).toBe('References 22 to 36 are still being checked')
  })

  it('shows the margin-note reference in the body excerpt by default', () => {
    setup({ inProgress: true, canApply: row => row.label.sourceNumber === 17 })
    expect(within(paper()).getByRole('list', { name: 'In-text citations of reference 17' })).toBeInTheDocument()
    expect(within(paper()).getByRole('button', { name: 'Open reference 17' })).toHaveClass('is-emphasized')
  })
})

function detailProps({ all = detailReferences(), inProgress = false, loading = false, checkId = 40 } = {}) {
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  return {
    checkId, references: all, stats: { total_refs: all.length, processed_refs: all.length }, isComplete: !inProgress,
    inProgress, loading, lists: [], fileName: 'paper.pdf', sourceType: 'file', paperSource: null, canReviewDocument: false,
    notices: null, legacy: {}, status: inProgress ? 'in_progress' : 'completed',
  }
}

const R1_TITLE = 'Reference title number 1 about citation verification'
const cards = () => screen.queryAllByRole('article')
const entry = number => within(paper()).getByRole('button', { name: new RegExp('^\\[' + number + '\\] ') })

describe('CheckDetail: initial reference when a saved check opens (variant B)', () => {
  it('opens [1] with its card and highlights its context without moving focus', () => {
    const before = document.activeElement
    render(<CheckDetail {...detailProps()} />)
    expect(cards()).toHaveLength(1)
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
    expect(entry(1)).toHaveAttribute('aria-pressed', 'true')
    const excerpt = within(paper()).getByRole('list', { name: 'In-text citations of reference 1' })
    expect(excerpt.querySelector('.sv-paper__context-selected')).toHaveTextContent('Earlier work is summarised in [1].')
    expect(within(side()).getByRole('button', { name: /^Reference 1:/ })).toHaveAttribute('aria-pressed', 'true')
    expect(document.activeElement).toBe(before)
  })

  it('does not scroll to the opening reference, but does to a reference the reader picks', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<CheckDetail {...detailProps()} />)
      expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
      expect(scrollIntoView).not.toHaveBeenCalled()
      fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
      expect(scrollIntoView).toHaveBeenCalled()
    } finally {
      delete Element.prototype.scrollIntoView
    }
  })

  it('treats the first click on the opening reference as a new scroll selection', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<CheckDetail {...detailProps()} />)
      const overview = within(side())
      fireEvent.click(overview.getByRole('button', { name: /^Warning/ }))
      fireEvent.click(overview.getByRole('button', { name: 'Show all' }))
      expect(scrollIntoView).not.toHaveBeenCalled()

      // The excerpt is just above the viewport while its entry (with card) is visible.
      const excerpt = within(paper()).getByRole('list', { name: 'In-text citations of reference 1' }).parentElement
      const bibliographyEntry = entry(1).closest('li')
      excerpt.getBoundingClientRect = () => new DOMRect(0, -60, 320, 40)
      bibliographyEntry.getBoundingClientRect = () => new DOMRect(0, 30, 320, 170)
      const square = overview.getByRole('button', { name: /^Reference 1:/ })
      fireEvent.click(square)
      expect(scrollIntoView.mock.contexts[0]).toBe(excerpt)

      // With the excerpt off-screen again, a true repeat still keeps the entry.
      fireEvent.click(square)
      expect(scrollIntoView.mock.contexts[1]).toBe(bibliographyEntry)
    } finally {
      delete Element.prototype.scrollIntoView
    }
  })

  it('opens the first regular reference when [1] is not part of the results', () => {
    render(<CheckDetail {...detailProps({ all: detailReferences().slice(1) })} />)
    expect(screen.getByRole('article', { name: 'Reference title number 2 about citation verification' })).toBeInTheDocument()
    expect(entry(2)).toHaveAttribute('aria-pressed', 'true')
  })

  it('waits for the saved references to load and then opens [1]', () => {
    const { rerender } = render(<CheckDetail {...detailProps({ all: [], loading: true })} />)
    expect(screen.getByText('Loading references…')).toBeInTheDocument()
    rerender(<CheckDetail {...detailProps()} />)
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
  })

  it('does not reopen the card after the reader closed it', () => {
    const { rerender } = render(<CheckDetail {...detailProps()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Close reference card' }))
    expect(cards()).toHaveLength(0)
    rerender(<CheckDetail {...detailProps({ all: detailReferences() })} />)
    expect(cards()).toHaveLength(0)
    expect(entry(1)).toHaveAttribute('aria-pressed', 'false')
  })

  it('keeps an explicit selection and a document deep link instead of [1]', () => {
    const { rerender } = render(<CheckDetail {...detailProps()} />)
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
    rerender(<CheckDetail {...detailProps({ all: detailReferences() })} />)
    expect(entry(17)).toHaveAttribute('aria-pressed', 'true')
    expect(cards()).toHaveLength(1)
    act(() => { window.dispatchEvent(new CustomEvent('refchecker:focus-reference', { detail: { refId: 18 } })) })
    expect(entry(18)).toHaveAttribute('aria-pressed', 'true')
    expect(entry(1)).toHaveAttribute('aria-pressed', 'false')
  })

  it('starts over for another check (MainPanel keys CheckDetail by check id)', () => {
    const { rerender } = render(<CheckDetail key={40} {...detailProps()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Close reference card' }))
    rerender(<CheckDetail key={42} {...detailProps({ checkId: 42 })} />)
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
  })

  it('keeps the running check without a card: progress, margin-note excerpt and empty state stay as before', () => {
    const { rerender } = render(<CheckDetail {...detailProps({ all: [], inProgress: true })} />)
    expect(within(paper()).getByText('Starting the check… References will appear here shortly.')).toBeInTheDocument()
    rerender(<CheckDetail {...detailProps({ all: runningCheck().results, inProgress: true })} />)
    expect(cards()).toHaveLength(0)
    expect(within(paper()).getByRole('status')).toHaveTextContent('References 22 to 36 are still being checked')
    expect(entry(1)).toHaveAttribute('aria-pressed', 'false')
    // Watched live, the check does not jump to [1] when it completes.
    rerender(<CheckDetail {...detailProps({ all: detailReferences() })} />)
    expect(cards()).toHaveLength(0)
  })
})
