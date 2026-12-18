import { act, render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { beforeEach, afterEach, describe, expect, it, vi } from 'vitest'

// API layer — addReferenceToCheck is the only call the add form makes (plus a
// best-effort verify which we no-op). The real useReferenceActions hook runs.
const addReferenceToCheck = vi.hoisted(() => vi.fn())
const verifyReferenceInCheck = vi.hoisted(() => vi.fn())
const decideReferenceWarning = vi.hoisted(() => vi.fn())
vi.mock('../../utils/api', () => ({
  addReferenceToCheck,
  verifyReferenceInCheck,
  decideReferenceWarning,
  removeReferenceFromCheck: vi.fn(),
}))

// Zustand stores — each hook applies the selector to a static mock state and
// exposes a matching getState(). selectedCheckId is truthy so the add form is
// enabled and handleAddRef proceeds to the API call. Built inside vi.hoisted so
// the helper is available to the hoisted vi.mock factories below.
const { historyState, checkState, styleState, mkStore } = vi.hoisted(() => {
  const mkStore = (state) => {
    const hook = (selector) => (selector ? selector(state) : state)
    hook.getState = () => state
    return hook
  }
  return {
    historyState: {
      selectedCheckId: 5,
      selectedCheck: null,
      selectCheck: vi.fn().mockResolvedValue(undefined),
      updateHistoryReference: vi.fn(),
      replaceHistoryReference: vi.fn(),
      optimisticApplyCorrection: vi.fn(),
      optimisticRevertCorrection: vi.fn(),
      optimisticRemoveReference: vi.fn(),
    },
    checkState: {
      statusFilter: [],
      references: [],
      updateReference: vi.fn(),
      removeReference: vi.fn(),
      restoreReference: vi.fn(),
      applyCorrectionInStore: vi.fn(),
      revertCorrectionInStore: vi.fn(),
    },
    styleState: { format: 'apa', setFormat: vi.fn(), styleOptions: {}, setStyleOptions: vi.fn() },
    mkStore,
  }
})
vi.mock('../../stores/useHistoryStore', () => ({ useHistoryStore: mkStore(historyState) }))
vi.mock('../../stores/useCheckStore', () => ({ useCheckStore: mkStore(checkState) }))
vi.mock('../../stores/useStyleStore', () => ({ useStyleStore: mkStore(styleState) }))

import CorrectionsView from './CorrectionsView'
import { referenceRowIdentity } from '../../utils/referenceIdentity'
import { useCorrectionDecisionsStore } from '../../stores/useCorrectionDecisionsStore'

// One flagged reference so `categorized` is non-empty and the toolbar (which
// hosts the "+ Add reference" toggle) renders instead of the empty state.
const FLAGGED_REFS = [{
  id: 'ref-1', index: 1, title: 'A Flagged Reference', status: 'error',
  errors: [{ error_type: 'doi', error_details: 'DOI mismatch' }],
  warnings: [], suggestions: [],
  corrected_reference: { doi: '10.1000/corrected' },
}]

let alertSpy
beforeEach(() => {
  addReferenceToCheck.mockReset()
  verifyReferenceInCheck.mockReset().mockResolvedValue({ data: {} })
  decideReferenceWarning.mockReset().mockResolvedValue({ data: {} })
  checkState.references = []
  checkState.currentCheckId = null
  checkState.updateReference.mockReset()
  checkState.applyCorrectionInStore.mockReset()
  checkState.revertCorrectionInStore.mockReset()
  historyState.selectedCheck = null
  historyState.updateHistoryReference.mockReset()
  historyState.replaceHistoryReference.mockReset()
  historyState.optimisticApplyCorrection.mockReset()
  historyState.optimisticRevertCorrection.mockReset()
  alertSpy = vi.spyOn(window, 'alert').mockImplementation(() => {})
})
afterEach(() => { alertSpy.mockRestore() })

const openAddForm = async () => {
  // The "+ Add reference" toggle button reveals the manual-add form.
  fireEvent.click(screen.getByRole('button', { name: /\+ add reference/i }))
  return screen.findByPlaceholderText('Title')
}

it('visibly labels the corrections citation-style picker', () => {
  render(<CorrectionsView references={FLAGGED_REFS} isCheckComplete />)

  const picker = screen.getByRole('combobox', { name: 'Citation style', exact: true })
  expect(picker.labels).toHaveLength(1)
  expect(picker.labels[0]).toBeVisible()
})

describe('CorrectionsView — R17 add-form 409 duplicate surfacing', () => {
  it('alerts "already reference [N]" when the backend rejects the manual add with 409', async () => {
    const err = new Error('Request failed with status code 409')
    err.response = { status: 409, data: { duplicate: true, existing_index: 4, message: 'Already reference [4] in this check.' } }
    addReferenceToCheck.mockRejectedValue(err)

    render(<CorrectionsView references={FLAGGED_REFS} isCheckComplete={true} />)
    const titleInput = await openAddForm()
    fireEvent.change(titleInput, { target: { value: 'Attention Is All You Need' } })
    fireEvent.click(screen.getByText('Save reference'))

    await waitFor(() => expect(alertSpy).toHaveBeenCalled())
    expect(alertSpy.mock.calls[0][0]).toMatch(/already reference \[4\]/i)
    // The friendly duplicate message wins over a generic "Add failed".
    expect(alertSpy.mock.calls[0][0]).not.toMatch(/add failed/i)
  })

  it('a successful add does not alert (no false duplicate path)', async () => {
    addReferenceToCheck.mockResolvedValue({ data: { reference: { id: 'manual-1' }, inserted_index: 2 } })

    render(<CorrectionsView references={FLAGGED_REFS} isCheckComplete={true} />)
    const titleInput = await openAddForm()
    fireEvent.change(titleInput, { target: { value: 'A Genuinely New Work' } })
    fireEvent.click(screen.getByText('Save reference'))

    await waitFor(() => expect(addReferenceToCheck).toHaveBeenCalled())
    expect(alertSpy).not.toHaveBeenCalled()
  })
})

describe('CorrectionsView — speculative match confirmation', () => {
  const candidateRef = [{
    id: 'candidate-1', index: 1, title: 'Original title', status: 'warning',
    errors: [], suggestions: [],
    warnings: [{
      error_type: 'possible_alternative',
      error_details: 'Title and authors could not be found. Possibly this title and authors were meant.',
      requires_user_confirmation: true,
    }],
    corrected_reference: { title: 'Possible intended title', authors: [{ name: 'Same Author' }] },
  }]

  it('shows the candidate and makes the replace-versus-retain choice explicit', () => {
    render(<CorrectionsView references={candidateRef} isCheckComplete={true} />)

    expect(document.body.textContent).toContain('Possible intended title')
    expect(document.body.textContent).toContain('Original title')
    expect(screen.getByRole('button', { name: 'Use matched paper' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Keep cited reference' })).toBeInTheDocument()
  })

  it('asks for the verdict and saves it without dismissing the possible match separately', async () => {
    render(<CorrectionsView references={candidateRef} isCheckComplete={true} />)

    fireEvent.click(screen.getByRole('button', { name: 'Keep cited reference' }))
    expect(decideReferenceWarning).not.toHaveBeenCalled()
    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Unverified', exact: true })))

    expect(decideReferenceWarning.mock.calls.map(call => call[2].decision)).toEqual(['kept_unverified'])
    expect(decideReferenceWarning).toHaveBeenCalledWith(5, 'id:candidate-1', expect.objectContaining({ decision: 'kept_unverified' }))
    expect(verifyReferenceInCheck).not.toHaveBeenCalled()
  })

  it('does not accept a possible match through the bulk apply action', () => {
    render(<CorrectionsView references={candidateRef} isCheckComplete={true} />)

    fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))

    expect(verifyReferenceInCheck).not.toHaveBeenCalled()
  })

  it('updates the clicked id rather than a neighbouring row with the same numeric index', async () => {
    const ref = { ...candidateRef[0], id: 14, index: 15 }
    checkState.currentCheckId = 5
    checkState.references = [
      { index: 14, title: 'Neighbouring reference' },
      ref,
    ]
    decideReferenceWarning.mockResolvedValue({
      data: { reference: { ...ref, status: 'unverified', warnings: [], user_verdict: { status: 'unverified' } } },
    })
    render(<CorrectionsView references={[ref]} isCheckComplete={true} />)

    fireEvent.click(screen.getByRole('button', { name: 'Keep cited reference' }))
    fireEvent.click(screen.getByRole('button', { name: 'Unverified', exact: true }))

    await waitFor(() => expect(checkState.updateReference).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ user_verdict: { status: 'unverified' } }),
      { replace: true },
    ))
  })
})

// The overview asks the same question as the reference card and saves it the same way.
describe('CorrectionsView — Keep original verdict', () => {
  const flagged = {
    ref_uid: 'keep-uid', index: 0, title: 'Reference kept as cited', status: 'error',
    errors: [{ error_type: 'doi', error_details: 'DOI mismatch' }], warnings: [], suggestions: [],
    corrected_reference: { doi: '10.1000/corrected' },
  }
  const judged = verdict => ({
    ...flagged, status: verdict, errors: [], corrected_reference: null,
    user_verdict: { status: verdict, original: { status: 'error', errors: flagged.errors, warnings: [], suggestions: [], corrected_reference: flagged.corrected_reference } },
  })
  const PROMPT = 'Keep the reference as cited and mark it as'
  const keep = () => screen.getByRole('button', { name: 'Keep original', exact: true })
  const prompt = () => screen.queryByRole('group', { name: PROMPT })
  beforeEach(() => useCorrectionDecisionsStore.getState().reset())

  it('asks Verified, Unverified or Cancel before saving anything', async () => {
    render(<CorrectionsView references={[flagged]} isCheckComplete />)
    expect(keep()).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(keep())

    expect(within(prompt()).getAllByRole('button').map(button => button.textContent)).toEqual(['Verified', 'Unverified', 'Cancel'])
    await waitFor(() => expect(within(prompt()).getByRole('button', { name: 'Verified' })).toHaveFocus())
    expect(keep()).toHaveAttribute('aria-expanded', 'true')
    expect(keep()).toHaveAttribute('aria-controls', prompt().id)
    expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
    expect(decideReferenceWarning).not.toHaveBeenCalled()
  })

  it('closes the question with Cancel and with Escape and returns focus to Keep original', async () => {
    render(<CorrectionsView references={[flagged]} isCheckComplete />)
    fireEvent.click(keep())
    fireEvent.click(within(prompt()).getByRole('button', { name: 'Cancel' }))
    expect(prompt()).toBeNull()
    await waitFor(() => expect(keep()).toHaveFocus())

    fireEvent.click(keep())
    fireEvent.keyDown(within(prompt()).getByRole('button', { name: 'Unverified' }), { key: 'Escape' })
    expect(prompt()).toBeNull()
    await waitFor(() => expect(keep()).toHaveFocus())
    expect(decideReferenceWarning).not.toHaveBeenCalled()
  })

  it.each([
    ['Verified', 'verified', 'Verified by you'],
    ['Unverified', 'unverified', 'Marked unverified by you'],
  ])('saves %s, shows the decision and moves focus to Undo decision', async (choice, verdict, label) => {
    checkState.currentCheckId = 5
    checkState.references = [flagged]
    decideReferenceWarning.mockResolvedValue({ data: { reference: judged(verdict) } })
    const view = render(<CorrectionsView references={[flagged]} isCheckComplete />)
    fireEvent.click(keep())
    await act(async () => fireEvent.click(within(prompt()).getByRole('button', { name: choice, exact: true })))

    expect(decideReferenceWarning).toHaveBeenCalledTimes(1)
    expect(decideReferenceWarning).toHaveBeenCalledWith(5, 'uid:keep-uid', {
      decision: 'kept_' + verdict, expected_id: null, expected_index: 0, expected_title: flagged.title,
    })
    expect(checkState.updateReference).toHaveBeenCalledWith(0, judged(verdict), { replace: true })
    expect(historyState.replaceHistoryReference).toHaveBeenCalledWith(5, judged(verdict), expect.any(Function))

    view.rerender(<CorrectionsView references={[judged(verdict)]} isCheckComplete />)
    expect(screen.getByText(label, { exact: true })).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Undo decision', exact: true })).toHaveFocus())
    expect(screen.queryByRole('button', { name: 'Keep original' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Apply' })).toBeNull()
    expect(prompt()).toBeNull()
  })

  it('keeps a judged reference listed and undoes the decision on request', async () => {
    decideReferenceWarning.mockResolvedValue({ data: { reference: flagged } })
    const view = render(<CorrectionsView references={[judged('verified')]} isCheckComplete />)
    expect(screen.getByText('Reference kept as cited', { exact: false })).toBeInTheDocument()
    expect(screen.getByText('Verified by you', { exact: true })).toBeInTheDocument()

    await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Undo decision', exact: true })))
    expect(decideReferenceWarning).toHaveBeenCalledWith(5, 'uid:keep-uid', expect.objectContaining({ decision: 'undo_kept' }))

    view.rerender(<CorrectionsView references={[flagged]} isCheckComplete />)
    await waitFor(() => expect(keep()).toHaveFocus())
    expect(screen.queryByText('Verified by you', { exact: true })).toBeNull()
  })

  it('reports a failed save, keeps the reference undecided and returns focus to Keep original', async () => {
    decideReferenceWarning.mockRejectedValue({ response: { status: 409, data: { detail: 'The reference changed. Refresh and try again.' } } })
    render(<CorrectionsView references={[flagged]} isCheckComplete />)
    fireEvent.click(keep())
    await act(async () => fireEvent.click(within(prompt()).getByRole('button', { name: 'Verified' })))

    expect(screen.getByRole('alert')).toHaveTextContent('The reference changed. Refresh and try again.')
    await waitFor(() => expect(keep()).toHaveFocus())
    expect(screen.queryByText('Verified by you', { exact: true })).toBeNull()
  })

  it('does not apply a correction to a kept reference through Apply all visible', () => {
    render(<CorrectionsView references={[judged('unverified')]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))

    expect(verifyReferenceInCheck).not.toHaveBeenCalled()
  })

  it('offers the verdict only after an applied correction was restored', async () => {
    const applied = { ...flagged, errors: [], corrected_reference: null, status: 'verified', _pre_correction: flagged }
    verifyReferenceInCheck.mockResolvedValue({ data: { reference: applied } })
    render(<CorrectionsView references={[flagged]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))

    expect(await screen.findByText('applied')).toBeInTheDocument()
    expect(keep()).toBeDisabled()
    expect(screen.getByRole('button', { name: /Restore/ })).toBeInTheDocument()
  })
})

describe('CorrectionsView — unverified references', () => {
  it('omits a not-found reference whose suggested correction would be unchanged', () => {
    const notFoundRef = {
      id: 'gorleben',
      index: 2,
      title: 'Gorleben',
      authors: ['Michael Bogacki'],
      year: 2016,
      cited_url: 'http://www.gns.de/gorleben',
      status: 'unverified',
      errors: [{ error_type: 'unverified', error_details: 'Web page not found (404)' }],
      warnings: [],
      suggestions: [],
      corrected_reference: null,
    }

    render(<CorrectionsView references={[notFoundRef]} isCheckComplete={true} />)

    expect(screen.getByText('No actionable corrections.')).toBeInTheDocument()
    expect(screen.queryByText('Gorleben')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument()
  })

  it('omits warning rows whose suggested correction is identical to the citation', () => {
    const warningRefs = [
      {
        id: 'energiewende', index: 12, title: 'Vorbild Deutsche Energiewende',
        authors: ['Forsa'], year: 2016, status: 'warning',
        cited_url: 'http://www.kernenergie.de/kernenergie-wAssets/docs/themen/2013-05-forsa-umfrage-kernkraft.pdf',
        errors: [],
        warnings: [{ error_type: 'url', error_details: 'Web page not found (404)' }],
        suggestions: [], corrected_reference: null,
      },
      {
        id: 'direkt-strom', index: 31, title: 'Direkt Strom',
        authors: ['Mirko Ravens'], year: 2016, status: 'warning',
        cited_url: 'https://www.eon.de/pk/de/strom/optimalstrom/optimalstrom-oeko.html',
        errors: [],
        warnings: [{ error_type: 'url', error_details: 'Source could not be confirmed' }],
        suggestions: [], corrected_reference: null,
      },
    ]

    render(<CorrectionsView references={warningRefs} isCheckComplete={true} />)

    expect(screen.getByText('No actionable corrections.')).toBeInTheDocument()
    expect(screen.queryByText(/Vorbild Deutsche Energiewende/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Direkt Strom/)).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Apply' })).not.toBeInTheDocument()
  })

  it('continues to show genuine correction errors beside an unverified result', () => {
    const notFoundRef = {
      id: 'missing', index: 2, title: 'Missing web page', status: 'unverified',
      errors: [{ error_type: 'unverified', error_details: 'Web page not found (404)' }],
      warnings: [], suggestions: [], corrected_reference: null,
    }
    const actionableRef = {
      id: 'wrong-year', index: 3, title: 'Actionable reference', status: 'error',
      errors: [{ error_type: 'year', error_details: 'Publication year differs' }],
      warnings: [], suggestions: [], corrected_reference: { year: 2022 },
    }

    render(<CorrectionsView references={[notFoundRef, actionableRef]} isCheckComplete={true} />)

    expect(screen.queryByText('Missing web page')).not.toBeInTheDocument()
    expect(screen.getByText(/Actionable reference/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Apply' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Keep original' })).toBeInTheDocument()
  })
})

describe('CorrectionsView — authoritative correction responses', () => {
  const original = () => ({
    id: 'partial', ref_uid: 'partial-uid', index: 3, title: 'Reference needing several changes',
    authors: ['Cited Author'], year: 2021, pages: '10-12', status: 'error',
    errors: [{ error_type: 'author', error_details: 'Author requires review' }], warnings: [],
    cited_metadata: { title: 'Reference needing several changes', authors: ['Cited Author'], year: 2021, pages: '10-12' },
    corrected_reference: { volume: '4', issue: '2', pages: '10-13', article_number: '123',
      edition: '3rd ed.', publisher: 'Publisher', series: 'Materials', isbn: '9780123456789' },
  })
  const serverPartial = ref => ({
    ...ref, ...ref.corrected_reference,
    cited_metadata: { ...ref.cited_metadata, ...ref.corrected_reference },
    status: 'warning', errors: [], warnings: [{ error_type: 'author', error_details: 'Author still requires review' }],
    corrected_reference: null,
  })
  const seed = ref => {
    checkState.currentCheckId = 5
    checkState.references = [ref]
    historyState.selectedCheck = { id: 5, results: [ref] }
  }

  it('uses the returned remaining issues and retains the full original undo snapshot', async () => {
    const ref = original()
    seed(ref)
    const updated = serverPartial(ref)
    verifyReferenceInCheck.mockResolvedValue({ data: { reference: updated } })
    render(<CorrectionsView references={[ref]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    await waitFor(() => expect(checkState.updateReference).toHaveBeenCalled())
    const [position, result, options] = checkState.updateReference.mock.calls[0]
    expect(position).toBe(0)
    expect(result).toEqual({ ...updated, _pre_correction: ref })
    expect(result.status).toBe('warning')
    expect(result.warnings).toEqual(updated.warnings)
    expect(options).toEqual({ replace: true })
    const [checkId, patch, findPosition] = historyState.replaceHistoryReference.mock.calls[0]
    expect(checkId).toBe(5)
    expect(patch(ref)).toEqual(result)
    expect(findPosition([{ ref_uid: 'other' }, ref])).toBe(1)
    expect(checkState.applyCorrectionInStore).not.toHaveBeenCalled()
    expect(historyState.optimisticApplyCorrection).not.toHaveBeenCalled()
  })

  it('keeps the current findings visible while a correction is being verified', async () => {
    const ref = original()
    seed(ref)
    let finish
    verifyReferenceInCheck.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    render(<CorrectionsView references={[ref]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(screen.getByRole('button', { name: 'Checking…' })).toBeDisabled()
    expect(checkState.updateReference).not.toHaveBeenCalled()
    expect(checkState.references[0]).toEqual(ref)
    finish({ data: { reference: serverPartial(ref) } })
    await waitFor(() => expect(checkState.updateReference).toHaveBeenCalled())
  })

  it('leaves the citation unchanged and shows a retryable error when Apply fails', async () => {
    const ref = original()
    seed(ref)
    verifyReferenceInCheck.mockRejectedValue({ response: { data: { detail: 'The source changed. Please try again.' } } })
    render(<CorrectionsView references={[ref]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The source changed. Please try again.')
    expect(checkState.updateReference).not.toHaveBeenCalled()
    expect(historyState.updateHistoryReference).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Restore/ })).not.toBeInTheDocument()
    expect(checkState.references[0]).toEqual(ref)
  })

  describe('B14 — friendly Apply failure messages', () => {
    const axiosError = (message, extra = {}) => Object.assign(new Error(message), { isAxiosError: true, ...extra })
    const timeout = () => axiosError('timeout of 90000ms exceeded', { code: 'ECONNABORTED', request: {} })

    it('shows a friendly message instead of the raw axios timeout string', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(timeout())
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('Verification is taking too long. Please try again.')
      expect(alert).not.toHaveTextContent(/timeout of|ms exceeded|ECONNABORTED/i)
      expect(checkState.updateReference).not.toHaveBeenCalled()
      expect(screen.getByRole('button', { name: 'Apply' })).toBeEnabled()
    })

    it('shows the friendly timeout message for Apply all visible', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(axiosError('timeout exceeded', { code: 'ETIMEDOUT', request: {} }))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))
      expect(await screen.findByRole('alert')).toHaveTextContent('Verification is taking too long. Please try again.')
      expect(checkState.updateReference).not.toHaveBeenCalled()
    })

    it('treats a gateway timeout (504) as a timeout, not as a raw server error', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(axiosError('Request failed with status code 504', {
        request: {}, response: { status: 504, data: '<html>504 Gateway Time-out</html>' },
      }))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('Verification is taking too long. Please try again.')
      expect(alert).not.toHaveTextContent(/504|Gateway|status code/i)
    })

    it('keeps the readable backend detail of a client-side rejection (409)', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(axiosError('Request failed with status code 409', {
        request: {}, response: { status: 409, data: { detail: 'The reference changed before verification started.' } },
      }))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('The reference changed before verification started.')
      expect(alert).not.toHaveTextContent(/status code/i)
    })

    it('keeps its own message when the server returns no updated reference', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockResolvedValue({ data: {} })
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      expect(await screen.findByRole('alert')).toHaveTextContent('The server returned no updated reference. Please try again.')
      expect(checkState.updateReference).not.toHaveBeenCalled()
    })

    it('hides raw server error details behind a friendly message', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(axiosError('Request failed with status code 500', {
        request: {}, response: { status: 500, data: { detail: 'Traceback (most recent call last): KeyError: doi' } },
      }))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('The server could not update this reference. Please try again.')
      expect(alert).not.toHaveTextContent(/Traceback|KeyError|status code/i)
    })

    it('explains a lost connection without the raw network error', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(axiosError('Network Error', { code: 'ERR_NETWORK', request: {} }))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('The connection was interrupted. Please try again.')
      expect(alert).not.toHaveTextContent('Network Error')
    })

    it('falls back to a generic message for unexpected client errors', async () => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockRejectedValue(new TypeError("Cannot read properties of undefined (reading 'data')"))
      render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('The reference could not be updated. Please try again.')
      expect(alert).not.toHaveTextContent(/Cannot read properties|TypeError/)
    })
  })

  it.each(['Restore', 'Reset decisions'])(
    'restores every original citation field through the server using %s', async action => {
      const ref = original()
      seed(ref)
      verifyReferenceInCheck.mockResolvedValueOnce({ data: { reference: serverPartial(ref) } })
      const view = render(<CorrectionsView references={[ref]} isCheckComplete />)
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
      await waitFor(() => expect(checkState.updateReference).toHaveBeenCalledTimes(1))
      const applied = checkState.updateReference.mock.calls[0][1]
      checkState.references = [applied]
      historyState.selectedCheck.results = [applied]
      view.rerender(<CorrectionsView references={[applied]} isCheckComplete />)
      // UID-based applied rows remain visible after their actionable patch is consumed.
      const restoreButton = action === 'Restore'
        ? screen.getByRole('button', { name: /Restore/ })
        : screen.getByRole('button', { name: 'Reset decisions' })
      verifyReferenceInCheck.mockResolvedValueOnce({ data: { reference: ref } })
      fireEvent.click(restoreButton)
      await waitFor(() => expect(verifyReferenceInCheck).toHaveBeenCalledTimes(2))
      expect(verifyReferenceInCheck.mock.calls[1][2].overrides).toMatchObject({
        title: ref.title, authors: ref.authors, year: 2021, pages: '10-12',
        volume: null, issue: null, article_number: null, edition: null, publisher: null, series: null, isbn: null,
      })
      await waitFor(() => expect(checkState.updateReference).toHaveBeenCalledTimes(2))
      expect(checkState.updateReference.mock.calls[1][1]).toEqual(ref)
      expect(checkState.updateReference.mock.calls[1][1]).not.toHaveProperty('_pre_correction')
    },
  )

  it('keeps an applied correction and its undo snapshot available after Restore fails', async () => {
    const ref = original()
    seed(ref)
    verifyReferenceInCheck.mockResolvedValueOnce({ data: { reference: serverPartial(ref) } })
    const view = render(<CorrectionsView references={[ref]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }))
    await waitFor(() => expect(checkState.updateReference).toHaveBeenCalledTimes(1))
    const applied = checkState.updateReference.mock.calls[0][1]
    checkState.references = [applied]
    historyState.selectedCheck.results = [applied]
    view.rerender(<CorrectionsView references={[applied]} isCheckComplete />)
    verifyReferenceInCheck.mockRejectedValueOnce(new Error('Restore failed. Please retry.'))
    fireEvent.click(screen.getByRole('button', { name: /Restore/ }))
    // Unknown client errors surface the generic, user-facing text (B14).
    expect(await screen.findByRole('alert')).toHaveTextContent('The reference could not be updated. Please try again.')
    expect(checkState.updateReference).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: /Restore/ })).toBeEnabled()
    expect(checkState.references[0]._pre_correction).toEqual(ref)
  })

  it('uses each server response when applying all visible corrections', async () => {
    const first = original()
    const second = { ...original(), id: 'second', ref_uid: 'second-uid', index: 4, title: 'Second reference needing changes' }
    checkState.currentCheckId = 5
    checkState.references = [first, second]
    historyState.selectedCheck = { id: 5, results: [first, second] }
    verifyReferenceInCheck.mockImplementation((_checkId, referenceId) => Promise.resolve({
      data: { reference: serverPartial(referenceId === 'uid:partial-uid' ? first : second) },
    }))
    render(<CorrectionsView references={[first, second]} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))
    await waitFor(() => expect(checkState.updateReference).toHaveBeenCalledTimes(2))
    for (const [, row, options] of checkState.updateReference.mock.calls) {
      expect(row.status).toBe('warning')
      expect(row.warnings[0].error_details).toBe('Author still requires review')
      expect(row._pre_correction.status).toBe('error')
      expect(options).toEqual({ replace: true })
    }
    expect(historyState.replaceHistoryReference).toHaveBeenCalledTimes(2)
  })

  it('re-resolves queued UIDs after a removal, verdict, and renumbering', async () => {
    useCorrectionDecisionsStore.getState().reset()
    const refs = Array.from({ length: 7 }, (_, index) => ({
      ...original(), id: 'ref-' + index, ref_uid: 'queue-' + index, index,
    }))
    checkState.currentCheckId = 5
    checkState.references = refs
    historyState.selectedCheck = { id: 5, results: refs }
    const finish = []
    verifyReferenceInCheck.mockImplementation((_checkId, key) => new Promise(resolve => {
      const ref = refs.find(row => 'uid:' + row.ref_uid === key)
      if (finish.length < 4) finish.push(() => resolve({ data: { reference: serverPartial(ref) } }))
      else resolve({ data: { reference: serverPartial(ref) } })
    }))
    render(<CorrectionsView references={refs} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))
    expect(verifyReferenceInCheck).toHaveBeenCalledTimes(4)

    // Keep stale visible props deliberately: the queued work must consult the stores.
    const reordered = [
      { ...refs[6], index: 0 }, ...refs.slice(0, 4), { ...refs[5], user_verdict: { status: 'verified' } },
    ]
    checkState.references = reordered
    historyState.selectedCheck = { id: 5, results: reordered }
    await act(async () => finish.forEach(done => done()))

    expect(verifyReferenceInCheck.mock.calls.slice(4)).toEqual([
      [5, 'uid:queue-6', expect.objectContaining({ expected_index: 0 })],
    ])
  })
})

describe('CorrectionsView — correction numbering', () => {
  it('uses bracket labels with distinct position provenance', async () => {
    const { referenceLabel } = await import('../../utils/correctionFields')
    // Row indexes are zero-based; the References list shows index + 1.
    expect(referenceLabel({ index: 2 })).toMatchObject({ entry: '[3]', fallbackHint: 'List position, not a citation number' })
    expect(referenceLabel({ index: 2, extraction_provenance: { entry_number: 14 } }).entry).toBe('[14]')
    expect(referenceLabel({ index: 0 }).entry).toBe('[1]')
    expect(referenceLabel({}).entry).toBe('Unnumbered reference')
  })
})


describe('CorrectionsView — shared document review state', () => {
  const flagged = (extra = {}) => ({
    index: 2, title: 'Legacy flagged reference', status: 'error',
    errors: [{ error_type: 'doi', error_details: 'DOI mismatch' }], warnings: [],
    corrected_reference: { doi: '10.1000/corrected' }, ...extra,
  })
  const clean = { index: 1, title: 'Clean reference', status: 'verified', errors: [], warnings: [] }

  it('keys bulk decisions by list position, matching the rendered rows', async () => {
    const refs = [clean, flagged()]
    checkState.references = refs
    historyState.selectedCheck = { id: 5, results: refs }
    verifyReferenceInCheck.mockResolvedValue({ data: { reference: { ...refs[1], errors: [], corrected_reference: null } } })
    render(<CorrectionsView references={refs.map(ref => ({ ...ref }))} isCheckComplete />)
    fireEvent.click(screen.getByRole('button', { name: 'Apply all visible' }))
    await waitFor(() => expect(verifyReferenceInCheck).toHaveBeenCalledWith(5, 'index:2', expect.anything()))
    expect(await screen.findByText('applied')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reset decisions' })).toBeEnabled()
  })

  it('shows a decision made in Document review in the Corrections tab', async () => {
    const ref = flagged({ ref_uid: 'shared-uid' })
    checkState.references = [ref]
    verifyReferenceInCheck.mockResolvedValue({ data: { reference: { ...ref, errors: [], corrected_reference: null } } })
    render(<>
      <div data-testid="review"><CorrectionsView references={[ref]} isCheckComplete focusReferenceKey={referenceRowIdentity(ref, 0)} /></div>
      <div data-testid="tab"><CorrectionsView references={[ref]} isCheckComplete /></div>
    </>)
    const review = within(screen.getByTestId('review'))
    expect(review.queryByRole('button', { name: 'Remove' })).toBeNull()
    expect(review.queryByRole('button', { name: 'Suggest alternative' })).toBeNull()
    fireEvent.click(review.getByRole('button', { name: 'Apply' }))
    const tab = within(screen.getByTestId('tab'))
    expect(tab.getByRole('button', { name: 'Checking…' })).toBeDisabled()
    expect(await tab.findByText('applied')).toBeInTheDocument()
    expect(tab.getByRole('button', { name: /Restore/ })).toBeInTheDocument()
    expect(verifyReferenceInCheck).toHaveBeenCalledTimes(1)
  })
})
