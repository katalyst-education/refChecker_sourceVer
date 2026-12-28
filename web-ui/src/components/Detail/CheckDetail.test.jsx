import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import CheckDetail from './CheckDetail'
import { useReferenceSearchStore } from '../../stores/useReferenceSearchStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useDocViewerStore } from '../../stores/useDocViewerStore'
import * as api from '../../utils/api'
import { detailReferences, runningCheck } from '../../spikes/detail-fixture.mjs'
import { expectHeadingOutline, headingLevels } from '../../test/headingOutline'

const actions = vi.hoisted(() => ({ current: null }))

vi.mock('./useDetailActions', () => ({ default: () => actions.current }))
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

function setup({ all = detailReferences(), removed = [], inProgress = false, canApply = () => false, legacy = {} } = {}) {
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
      canReviewDocument={false} notices={null} legacy={legacy} />,
  )
  return { handleRestoreRef, snapshots }
}

const paper = () => screen.getByRole('region', { name: 'Document' })
const side = () => screen.getByRole('complementary', { name: 'References overview' })

describe('CheckDetail heading outline', () => {
  it('descends from the document title without skipping a level in the document view', () => {
    setup()
    expect(screen.getByRole('heading', { level: 2, name: 'References' })).toBeInTheDocument()
    expect(within(side()).getAllByRole('heading').map(heading => heading.tagName)).toEqual(['H2', 'H2'])
    expect(headingLevels()).toContain(3)
    expectHeadingOutline()
  })

  it('keeps the outline in the Chat & summarize tab', () => {
    setup()
    fireEvent.click(screen.getByRole('tab', { name: 'Chat & summarize' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Summary' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'Chat' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 3, name: 'Summary of this check' })).toBeInTheDocument()
    expectHeadingOutline()
  })

  it('titles a view from the More views menu directly below the document title', () => {
    setup({ legacy: { corrections: <p>Legacy corrections</p> } })
    fireEvent.click(screen.getByRole('button', { name: 'More views' }))
    fireEvent.click(screen.getByRole('menuitem', { name: 'Corrections overview' }))
    expect(screen.getByRole('heading', { level: 2, name: 'Corrections overview' })).toBeInTheDocument()
    expectHeadingOutline()
  })
})

describe('CheckDetail: removed references in the body excerpt', () => {
  it('never shows a removed reference by default, but on request from the disclosure', () => {
    setup({ removed: [4] })
    expect(within(paper()).queryByText(R4_FIRST, { exact: false })).not.toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'In-text citations of reference 1' })).toBeInTheDocument()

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
    await waitFor(() => expect(screen.queryByRole('list', { name: /In-text citations/ })).not.toBeInTheDocument())
  })

  it('selecting another reference replaces the removed display', () => {
    setup({ removed: [4] })
    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
    expect(within(paper()).queryByText(R4_FIRST, { exact: false })).not.toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'In-text citations of reference 17' })).toBeInTheDocument()
    expect(within(side()).getByRole('button', { name: 'Show reference [4] in document' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('keeps the removed display under a status filter', () => {
    setup({ removed: [4] })
    fireEvent.click(within(side()).getByRole('button', { name: 'Show reference [4] in document' }))
    fireEvent.click(within(side()).getByRole('button', { name: /^Warning/ }))
    expect(within(paper()).getByRole('list', { name: 'In-text citations of removed reference 4' })).toBeInTheDocument()
  })
})

function renderEmpty({ inProgress, statusMessage = '', status = inProgress ? 'in_progress' : 'completed', failureClass = null }) {
  actions.current = {
    refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
    corrections: { decisions: {} },
    forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
    remove: vi.fn(),
  }
  render(
    <CheckDetail checkId={41} references={[]} stats={{ total_refs: 0, processed_refs: 0 }}
      isComplete={!inProgress} inProgress={inProgress} lists={[]} fileName="fresh.pdf" sourceType="file" paperSource={null}
      canReviewDocument={false} notices={null} legacy={{}} statusMessage={statusMessage} status={status} failureClass={failureClass} />,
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

  it('marks a cancelled check as partial and keeps its unchecked references visible', () => {
    actions.current = {
      refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
      corrections: { decisions: {} },
      forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
      remove: vi.fn(),
    }
    const [checked, unchecked] = detailReferences()
    render(
      <CheckDetail checkId={42} references={[checked, { ...unchecked, status: 'pending', errors: [], warnings: [] }]}
        stats={{ total_refs: 2, processed_refs: 1 }} isComplete inProgress={false} lists={[]} fileName="cut.pdf"
        sourceType="file" paperSource={null} canReviewDocument={false} notices={null} legacy={{}} status="cancelled" />,
    )
    expect(screen.getByRole('heading', { name: 'cut.pdf' }).parentElement).toHaveTextContent(/^.*Cancelled — 1 of 2 checked/)
    expect([...paper().querySelectorAll('.sv-entry--not-checked')].map(entry => entry.dataset.refId)).toHaveLength(1)
  })

  it('offers no Edit or Remove for references a cancelled check never checked (they have no stored result)', () => {
    actions.current = {
      refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null, handleRestoreRef: vi.fn() },
      corrections: { decisions: {} },
      forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
      remove: vi.fn(),
    }
    const [checked, unchecked] = detailReferences()
    render(
      <CheckDetail checkId={42} references={[checked, { ...unchecked, status: 'pending', errors: [], warnings: [] }]}
        stats={{ total_refs: 2, processed_refs: 1 }} isComplete inProgress={false} lists={[]} fileName="cut.pdf"
        sourceType="file" paperSource={null} canReviewDocument={false} notices={null} legacy={{}} status="cancelled" />,
    )
    const uncheckedEntry = paper().querySelector('.sv-entry--not-checked')
    fireEvent.click(uncheckedEntry.querySelector('.sv-entry__text'))
    expect(within(uncheckedEntry).getByRole('button', { name: 'Edit original text' })).toBeDisabled()
    expect(within(uncheckedEntry).getByRole('button', { name: 'Remove reference' })).toBeDisabled()

    const checkedEntry = [...paper().querySelectorAll('.sv-entry')].find(node => node !== uncheckedEntry)
    fireEvent.click(checkedEntry.querySelector('.sv-entry__text'))
    expect(within(checkedEntry).getByRole('button', { name: 'Edit original text' })).toBeEnabled()
    expect(within(checkedEntry).getByRole('button', { name: 'Remove reference' })).toBeEnabled()
  })

  it('names an error that stopped the check before extraction', () => {
    renderEmpty({ inProgress: false, status: 'error' })
    expect(within(paper()).getByText('The check stopped with an error before any references were extracted.')).toBeInTheDocument()
  })

  it('explains the cause when the stored failure class is known', () => {
    renderEmpty({ inProgress: false, status: 'error', failureClass: 'unreadable_file' })
    expect(within(paper()).getByText(/^The check stopped before any references were extracted\. The file could not be read\./)).toBeInTheDocument()
  })

  it('keeps the generic error text for legacy exception names', () => {
    renderEmpty({ inProgress: false, status: 'error', failureClass: 'ValueError' })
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
  it('asks before cancelling, keeps checking on decline and shows a rejected stop on this check only', async () => {
    const history = useHistoryStore.getState()
    const cancel = vi.spyOn(api, 'cancelCheck').mockRejectedValueOnce(new Error('Connection lost'))
    const refresh = vi.fn(async () => {
      useHistoryStore.setState({ error: 'Could not load history' })
    })
    useHistoryStore.setState({ selectedCheckId: 40, selectedCheck: { id: 40, session_id: 'stop-test' }, fetchHistory: refresh })
    try {
      const { rerender } = render(<CheckDetail key={40} {...detailProps({ all: withPending(15, 16), inProgress: true })} />)
      fireEvent.click(screen.getByRole('button', { name: 'Cancel check' }))
      const dialog = screen.getByRole('dialog', { name: 'Cancel this check?' })
      expect(dialog).toHaveTextContent('2 references not checked yet')
      fireEvent.click(within(dialog).getByRole('button', { name: 'Keep checking' }))
      expect(cancel).not.toHaveBeenCalled()
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Cancel check' }))
      fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel check' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('Could not confirm cancellation of this check.')
      expect(cancel).toHaveBeenCalledExactlyOnceWith('stop-test')
      expect(refresh).toHaveBeenCalledOnce()
      expect(screen.getByRole('button', { name: 'Cancel check' })).toBeEnabled()
      expect(within(paper()).getByRole('status')).toHaveTextContent('References 15 to 16 are still being checked')

      // A server-confirmed completion can replace the progress without hiding the notice.
      rerender(<CheckDetail key={40} {...detailProps()} />)
      expect(screen.getByRole('alert')).toBe(alert)
      expect(screen.queryByRole('button', { name: 'Cancel check' })).not.toBeInTheDocument()
      rerender(<CheckDetail key={42} {...detailProps({ checkId: 42 })} />)
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    } finally {
      cancel.mockRestore()
      useHistoryStore.setState(history)
    }
  })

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

  it('shows no automatic excerpt while running and puts the selected context by its card', () => {
    setup({ inProgress: true, canApply: row => row.label.sourceNumber === 17 })
    expect(screen.queryByRole('list', { name: /In-text citations/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()

    fireEvent.click(entry(17))
    const context = screen.getByRole('list', { name: 'In-text citations of reference 17' })
    expect(context.closest('.sv-paper')).toBeNull()
    expect(context.parentElement.nextElementSibling).toBe(screen.getByRole('article'))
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

describe('CheckDetail: context in the reference details slot', () => {
  it('moves the selected context directly above its card without a second passage disclosure', () => {
    render(<CheckDetail {...detailProps()} />)
    fireEvent.click(entry(17))
    const context = screen.getByRole('list', { name: 'In-text citations of reference 17' })
    const card = screen.getByRole('article')
    expect(context.closest('.sv-paper')).toBeNull()
    expect(context.parentElement.nextElementSibling).toBe(card)
    expect(screen.queryByRole('button', { name: /^Show .*citing passage/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'In-text citations of reference 1' })).not.toBeInTheDocument()
  })

  it('puts context and editor within the selected mobile entry without jumping or clearing the draft', () => {
    const scroll = vi.fn()
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    Element.prototype.scrollIntoView = scroll
    try {
      render(<CheckDetail {...detailProps()} />)
      const target = entry(17)
      actions.current.refs.isReverifying = () => false
      target.focus()
      fireEvent.click(target)
      const context = within(target.closest('li')).getByRole('list', { name: 'In-text citations of reference 17' })
      expect(context.parentElement.nextElementSibling).toBe(screen.getByRole('article'))
      expect(target).toHaveFocus()
      expect(scroll).not.toHaveBeenCalled()
      fireEvent.click(within(target.closest('li')).getByRole('button', { name: 'Edit original text' }))
      const title = screen.getByRole('textbox', { name: 'Title' })
      fireEvent.change(title, { target: { value: 'Unsubmitted draft' } })
      expect(context.parentElement.nextElementSibling).toBe(screen.getByRole('form', { name: 'Edit reference [17]' }))
      const view = within(context).getAllByRole('button', { name: 'View in document' })[0]
      expect(view).toHaveAccessibleDescription(view.previousElementSibling.textContent)
      expect(view.previousElementSibling.textContent).not.toBe('')
      fireEvent.click(view)
      expect(useDocViewerStore.getState().citation).toMatchObject({ refId: 'uid:r17', checkId: 40, text: expect.any(String) })
      expect(title).toHaveValue('Unsubmitted draft')
    } finally {
      useDocViewerStore.getState().clearCitation()
      vi.unstubAllGlobals()
      delete Element.prototype.scrollIntoView
    }
  })
})

describe('CheckDetail: keeping the clicked bibliography row in place', () => {
  it.each([['desktop', false], ['narrow', true]])('on first selection without a selection and on close (%s)', async (_, narrow) => {
    vi.stubGlobal('matchMedia', () => ({ matches: narrow }))
    try {
      render(<main><CheckDetail {...detailProps()} /></main>)
      const pane = screen.getByRole('main')
      let scrollTop = 1000
      Object.defineProperty(pane, 'scrollTop', { configurable: true, get: () => scrollTop, set: value => { scrollTop = Math.max(0, value) } })
      fireEvent.click(screen.getByRole('button', { name: 'Close reference card' }))
      const fallback = () => paper().querySelector(':scope > .sv-paper__body')
      expect(fallback()).toBeNull()
      const row = entry(17)
      row.getBoundingClientRect = () => new DOMRect(0, 500 + 1000 - scrollTop, 320, 40)

      fireEvent.click(row)
      expect(row).toHaveAttribute('aria-pressed', 'true')
      expect(fallback()).toBeNull()
      expect(row.getBoundingClientRect().top).toBe(500)
      // Native scroll anchoring must not add a second correction in this frame.
      expect(pane.style.overflowAnchor).toBe('none')

      fireEvent.click(screen.getByRole('button', { name: 'Close reference card' }))
      expect(row).toHaveAttribute('aria-pressed', 'false')
      expect(fallback()).toBeNull()
      expect(row.getBoundingClientRect().top).toBe(500)
      expect(row).toHaveFocus()
      await act(() => new Promise(resolve => setTimeout(resolve, 100)))
      expect(pane.style.overflowAnchor).toBe('')
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

describe('CheckDetail: editing a reference in its card slot', () => {
  const edit = () => within(paper()).getByRole('button', { name: 'Edit original text' })
  const editor = number => screen.getByRole('form', { name: 'Edit reference [' + number + ']' })
  const titleField = () => screen.getByRole('textbox', { name: 'Title' })
  const accepted = { operation_id: 'our-edit', check_id: 40, reference_key: 'uid:r1', status: 'queued', created: true }
  const register = operation => useReferenceSearchStore.getState().register(operation)
  const terminal = (operation, type, extra = {}) => act(() => useReferenceSearchStore.getState().handleMessage({
    ...operation, sequence: 2, type: 'reference_search_' + type, ...extra,
  }))

  beforeEach(() => useReferenceSearchStore.setState({ operations: {} }))

  function renderEditor(handleEditMetadata = vi.fn()) {
    const props = detailProps()
    actions.current.refs.handleEditMetadata = handleEditMetadata
    actions.current.refs.isReverifying = () => false
    const screen = render(<CheckDetail {...props} />)
    fireEvent.click(edit())
    return { ...screen, props }
  }

  it('replaces the desktop card and returns focus to the edit button on cancel', () => {
    renderEditor()
    expect(editor(1).closest('.sv-detail-slot').parentElement).toHaveClass('sv-canvas__aside')
    expect(cards()).toHaveLength(0)
    expect(titleField()).toHaveFocus()
    fireEvent.change(titleField(), { target: { value: 'Unsaved title' } })
    fireEvent.click(within(editor(1)).getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
    expect(edit()).toHaveFocus()
    fireEvent.click(edit())
    expect(titleField()).toHaveValue(R1_TITLE)
  })

  it('uses the selected entry as the narrow slot and supports Escape', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: true }))
    try {
      renderEditor()
      expect(editor(1).closest('li')).toBe(entry(1).closest('li'))
      expect(screen.queryByRole('separator', { name: /^Resize/ })).not.toBeInTheDocument()
      fireEvent.keyDown(titleField(), { key: 'Escape' })
      expect(within(entry(1).closest('li')).getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
      expect(edit()).toHaveFocus()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('preserves the draft, error and pending save across layout changes, closing only after its own success', async () => {
    const media = new EventTarget()
    media.matches = false
    vi.stubGlobal('matchMedia', () => media)
    const resize = narrow => act(() => { media.matches = narrow; media.dispatchEvent(new Event('change')) })
    const retry = { ...accepted, operation_id: 'retry' }
    const save = vi.fn().mockRejectedValueOnce({ response: { data: { detail: 'Cannot verify right now' } } })
      .mockImplementationOnce(async () => { register(accepted); return accepted })
      .mockImplementationOnce(async () => { register(retry); return retry })
    try {
      renderEditor(save)
      fireEvent.change(titleField(), { target: { value: 'Edited title' } })
      resize(true)
      expect(editor(1).closest('li')).toBe(entry(1).closest('li'))
      expect(titleField()).toHaveValue('Edited title')
      fireEvent.submit(editor(1))
      expect(await screen.findByText('Cannot verify right now')).toHaveAttribute('role', 'alert')
      resize(false)
      expect(screen.getByRole('alert')).toHaveTextContent('Cannot verify right now')
      await act(async () => fireEvent.submit(editor(1)))
      expect(editor(1)).toHaveAttribute('aria-busy', 'true')
      terminal({ ...accepted, operation_id: 'wrong-job' }, 'completed', { reference: detailReferences()[0] })
      fireEvent.click(screen.getByRole('tab', { name: 'References' }))
      expect(editor(1)).toHaveAttribute('aria-busy', 'true')
      resize(true)
      expect(editor(1)).toHaveAttribute('aria-busy', 'true')
      expect(titleField()).toHaveValue('Edited title')
      terminal(accepted, 'error', { message: 'Worker failed' })
      expect(screen.getByRole('alert')).toHaveTextContent('Worker failed')
      expect(titleField()).toHaveValue('Edited title')
      await act(async () => fireEvent.submit(editor(1)))
      resize(false)
      expect(editor(1)).toHaveAttribute('aria-busy', 'true')
      terminal(retry, 'completed', { reference: detailReferences()[0] })
      expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
      expect(save).toHaveBeenLastCalledWith(expect.objectContaining({ title: R1_TITLE }), 0,
        expect.objectContaining({ title: 'Edited title' }), expect.anything())
      expect(edit()).toHaveFocus()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('does not treat a deduplicated verification as saving this draft', async () => {
    const foreign = { ...accepted, created: false }
    renderEditor(async () => { register(foreign); return foreign })
    fireEvent.change(titleField(), { target: { value: 'Not submitted' } })
    await act(async () => fireEvent.submit(editor(1)))
    expect(screen.getByRole('alert')).toHaveTextContent(/already being checked/i)
    terminal(foreign, 'completed', { reference: detailReferences()[0] })
    expect(titleField()).toHaveValue('Not submitted')
    expect(editor(1)).toHaveAttribute('aria-busy', 'false')
  })

  it('keeps a rejected draft visible even when the foreign job changes its filtered status', async () => {
    const foreign = { ...accepted, created: false }
    const { props, rerender } = renderEditor(async () => { register(foreign); return foreign })
    fireEvent.click(within(side()).getByRole('button', { name: /^Verified/ }))
    fireEvent.change(titleField(), { target: { value: 'Not submitted' } })
    await act(async () => fireEvent.submit(editor(1)))
    const updated = { ...props.references[0], status: 'unverified' }
    terminal(foreign, 'completed', { reference: updated })
    rerender(<CheckDetail {...props} references={[updated, ...props.references.slice(1)]} />)
    expect(titleField()).toHaveValue('Not submitted')
    expect(screen.getByRole('alert')).toHaveTextContent(/already being checked/i)
  })

  it('checks the accepted job by ID if another job has displaced it in the row store', async () => {
    const snapshot = vi.spyOn(api, 'getReferenceSearch').mockResolvedValue({ data: {
      ...accepted, status: 'error', error_message: 'Original job failed',
    } })
    try {
      renderEditor(async () => { register(accepted); return accepted })
      fireEvent.change(titleField(), { target: { value: 'Still our draft' } })
      await act(async () => fireEvent.submit(editor(1)))
      await act(async () => register({ ...accepted, operation_id: 'next-job', status: 'completed' }))
      expect(snapshot).toHaveBeenCalledWith(accepted.operation_id)
      expect(screen.getByRole('alert')).toHaveTextContent('Original job failed')
      expect(titleField()).toHaveValue('Still our draft')
    } finally {
      snapshot.mockRestore()
    }
  })

  it('refreshes the saved card instead of applying an older snapshot over a newer job', async () => {
    const snapshot = vi.spyOn(api, 'getReferenceSearch').mockResolvedValue({ data: {
      ...accepted, status: 'completed', reference: detailReferences()[0],
    } })
    const { selectCheck, selectedCheckId } = useHistoryStore.getState()
    const refresh = vi.fn(async () => {})
    useHistoryStore.setState({ selectedCheckId: 40, selectCheck: refresh })
    try {
      renderEditor(async () => { register(accepted); return accepted })
      await act(async () => fireEvent.submit(editor(1)))
      await act(async () => register({ ...accepted, operation_id: 'next-job', status: 'running' }))
      expect(refresh).toHaveBeenCalledWith(40, { force: true })
      expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
    } finally {
      useHistoryStore.setState({ selectCheck, selectedCheckId })
      snapshot.mockRestore()
    }
  })

  it('does not close a different editor when an earlier removal succeeds', async () => {
    let finishRemove
    render(<CheckDetail {...detailProps()} />)
    actions.current.remove.mockImplementation(() => new Promise(resolve => { finishRemove = resolve }))
    actions.current.refs.isReverifying = () => false
    fireEvent.click(screen.getByRole('button', { name: 'Remove reference' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Remove' }))
    fireEvent.click(entry(2))
    fireEvent.click(edit())
    fireEvent.change(titleField(), { target: { value: 'Second draft' } })
    await act(async () => finishRemove({ snapshot: { _stashKey: 'r1', title: R1_TITLE } }))
    expect(editor(2)).toBeInTheDocument()
    expect(titleField()).toHaveValue('Second draft')
  })

  it('does not close or refocus a new selection when the old request completes', async () => {
    let finishSave
    renderEditor(() => new Promise(resolve => { finishSave = resolve }))
    fireEvent.submit(editor(1))
    expect(within(editor(1)).getByRole('button', { name: 'Checking…' })).toBeDisabled()
    fireEvent.click(entry(2))
    fireEvent.click(edit())
    expect(titleField()).toHaveValue('Reference title number 2 about citation verification')
    expect(within(editor(2)).getByRole('button', { name: 'Save and check' })).toBeEnabled()
    await act(async () => { register(accepted); finishSave(accepted) })
    terminal(accepted, 'completed', { reference: detailReferences()[0] })
    expect(editor(2)).toBeInTheDocument()
    expect(titleField()).toHaveFocus()
  })
})

describe('CheckDetail: initial reference when a saved check opens (variant B)', () => {
  it('opens [1] with its card and highlights its context without moving focus', () => {
    const before = document.activeElement
    render(<CheckDetail {...detailProps()} />)
    expect(cards()).toHaveLength(1)
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
    expect(entry(1)).toHaveAttribute('aria-pressed', 'true')
    const excerpt = screen.getByRole('list', { name: 'In-text citations of reference 1' })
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

  it('reveals an off-screen opening reference on request but does not move a visible row on repeat', () => {
    const scrollIntoView = vi.fn()
    Element.prototype.scrollIntoView = scrollIntoView
    try {
      render(<CheckDetail {...detailProps()} />)
      const overview = within(side())
      fireEvent.click(overview.getByRole('button', { name: /^Warning/ }))
      fireEvent.click(overview.getByRole('button', { name: 'Show all' }))
      expect(scrollIntoView).not.toHaveBeenCalled()

      const bibliographyEntry = entry(1)
      bibliographyEntry.getBoundingClientRect = () => new DOMRect(0, -60, 320, 40)
      const square = overview.getByRole('button', { name: /^Reference 1:/ })
      fireEvent.click(square)
      expect(scrollIntoView.mock.contexts[0]).toBe(bibliographyEntry)

      bibliographyEntry.getBoundingClientRect = () => new DOMRect(0, 30, 320, 40)
      fireEvent.click(square)
      expect(scrollIntoView).toHaveBeenCalledTimes(1)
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

  it('returns from a legacy citation highlight to its UID, not another reference with the same numeric id', () => {
    const [other, target] = detailReferences()
    const uidOnly = { ...target, id: undefined, citation_contexts: [{ sentence: 'This result follows from [2].', marker: '[2]' }] }
    render(<CheckDetail {...detailProps({ all: [other, uidOnly] })} />)
    fireEvent.click(entry(2))
    fireEvent.click(screen.getByRole('button', { name: /^About this paper/ }))
    const sheet = within(screen.getByRole('dialog'))
    fireEvent.click(sheet.getByRole('button', { name: 'Show all details and tools' }))
    fireEvent.click(sheet.getByTitle('Show citation contexts'))
    fireEvent.click(sheet.getByRole('button', { name: 'View in document' }))
    const { refId } = useDocViewerStore.getState().citation
    useDocViewerStore.getState().clearCitation()
    fireEvent.click(sheet.getByRole('button', { name: 'Close additional information' }))
    fireEvent.click(entry(1))

    act(() => window.dispatchEvent(new CustomEvent('refchecker:focus-reference', { detail: { refId } })))

    expect(entry(2)).toHaveAttribute('aria-pressed', 'true')
    expect(entry(1)).toHaveAttribute('aria-pressed', 'false')
    expect(refId).toBe('uid:' + target.ref_uid)
  })

  it('starts over for another check (MainPanel keys CheckDetail by check id)', () => {
    const { rerender } = render(<CheckDetail key={40} {...detailProps()} />)
    fireEvent.click(screen.getByRole('button', { name: 'Close reference card' }))
    rerender(<CheckDetail key={42} {...detailProps({ checkId: 42 })} />)
    expect(screen.getByRole('article', { name: R1_TITLE })).toBeInTheDocument()
  })

  it('keeps the running check without a card: progress and empty state stay as before', () => {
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

describe('CheckDetail: reference files', () => {
  const file = (id, reference) => ({ id, name: 'source_' + id + '.pdf', type: 'PDF', size: 2048, archive: null, reference, match: { state: 'assigned', reason: 'Title and author match.', candidates: [reference] } })
  const load = () => vi.spyOn(api, 'getCheckAttachments').mockResolvedValue({ data: { files: [file(1, 'r17'), file(2, 'r17')], limits: { files: 100, file_bytes: 1048576, total_bytes: 1048576 } } })
  // The answer is there at once. Waiting for a button by its role takes seconds in this page on a slow machine.
  const setupWithFiles = async () => {
    const asked = load()
    setup()
    await act(async () => {})
    return asked
  }
  const matchMedia = window.matchMedia
  afterEach(() => {
    window.matchMedia = matchMedia
    vi.restoreAllMocks()
  })

  it('shows the files of the clicked reference in the sidebar and nothing for the others', async () => {
    await setupWithFiles()
    expect(screen.getByRole('button', { name: 'Reference files (2)' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /^Reference files of/ })).not.toBeInTheDocument()
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
    const block = within(side()).getByRole('region', { name: 'Reference files of [17]' })
    expect(within(block).getAllByRole('link', { name: /^Open/ })).toHaveLength(2)
    expectHeadingOutline()
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 18:/ }))
    expect(screen.queryByRole('region', { name: /^Reference files of/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: /file/i })).not.toBeInTheDocument()
  })

  it('asks again when a correction changes what files are compared with', async () => {
    const asked = load()
    const props = { checkId: 40, stats: { total_refs: 36, processed_refs: 36 }, isComplete: true, inProgress: false, lists: [], fileName: 'paper.pdf',
      sourceType: 'file', paperSource: null, canReviewDocument: false, notices: null, legacy: {} }
    setup()
    cleanup()
    asked.mockClear()
    const references = detailReferences()
    const view = render(<CheckDetail {...props} references={references} />)
    await act(async () => {})
    expect(asked).toHaveBeenCalledTimes(1)
    view.rerender(<CheckDetail {...props} references={references.map(item => ({ ...item }))} />)
    expect(asked).toHaveBeenCalledTimes(1)
    for (const [calls, change] of [[2, { year: 1999 }], [3, { year: 1999, authors: ['Someone Else'] }]]) {
      view.rerender(<CheckDetail {...props} references={references.map((item, index) => (index ? item : { ...item, ...change }))} />)
      await act(async () => {})
      expect(asked).toHaveBeenCalledTimes(calls)
    }
  })

  it('asks again when the server has stored a removal or its undo', async () => {
    const asked = load()
    const props = { checkId: 40, stats: { total_refs: 36, processed_refs: 36 }, isComplete: true, inProgress: false, lists: [], fileName: 'paper.pdf',
      sourceType: 'file', paperSource: null, canReviewDocument: false, notices: null, legacy: {} }
    setup()
    cleanup()
    const references = detailReferences()
    const view = render(<CheckDetail {...props} references={references} />)
    await act(async () => {})
    asked.mockClear()
    const show = async (rows, removedRefs) => {
      actions.current = { ...actions.current, refs: { ...actions.current.refs, removedRefs } }
      view.rerender(<CheckDetail {...props} references={rows} />)
      await act(async () => {})
    }
    // The row goes away at once; that the server knows shows in its list of removed references.
    await show(references.slice(1), [])
    await show(references.slice(1), [{ ...references[0], _stashKey: 'r1', _originalPosition: 0 }])
    expect(asked).toHaveBeenCalledTimes(2)
    await show(references, [])
    expect(asked).toHaveBeenCalledTimes(3)
  })

  it('puts them below the card on a narrow page, which has no sidebar next to it', async () => {
    window.matchMedia = query => ({ matches: query.includes('1100px'), addEventListener() {}, removeEventListener() {} })
    await setupWithFiles()
    fireEvent.click(within(side()).getByRole('button', { name: /^Reference 17:/ }))
    expect(within(side()).queryByRole('region', { name: /^Reference files of/ })).not.toBeInTheDocument()
    expect(within(paper()).getByRole('region', { name: 'Reference files of [17]' })).toBeInTheDocument()
  })
})
