import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CheckDetail from './CheckDetail'
import { detailReferences } from '../../spikes/detail-fixture.mjs'

const mocks = vi.hoisted(() => ({
  canDelete: true, reextraction: {}, previewCheckLibraryRemoval: vi.fn(), removeCheckFromLibrary: vi.fn(),
}))
vi.mock('../../utils/api', async load => ({ ...await load(),
  previewCheckLibraryRemoval: mocks.previewCheckLibraryRemoval, removeCheckFromLibrary: mocks.removeCheckFromLibrary }))
vi.mock('./useDetailActions', () => ({ default: () => ({
  refs: { removedRefs: [], canRemoveOrRestore: true, globalBusy: null }, corrections: { decisions: {} },
  forRow: () => ({ canApply: false, decision: null, on: new Proxy({}, { get: () => () => {} }) }),
  remove: () => {}, canDeleteFromLibrary: mocks.canDelete,
}) }))
vi.mock('../../hooks/useReferenceListMutations', () => ({ default: () => ({ busy: false, error: '', setError: () => {} }) }))
vi.mock('../../hooks/useReferenceReextraction', () => ({ default: () => ({ count: 0, start: () => {}, ...mocks.reextraction }) }))
vi.mock('../MainPanel/ReferenceReextractionButton', () => ({ ReextractionFeedback: () => null }))
vi.mock('./CitationViewerHost', () => ({ default: () => null }))

const name = 'Remove references from library'
const more = () => screen.queryByRole('button', { name: /^More views/ })
const show = (props = {}) => {
  const references = detailReferences()
  render(<CheckDetail checkId={40} references={references} stats={{ total_refs: references.length, processed_refs: references.length }}
    isComplete inProgress={false} lists={[]} fileName="paper.pdf" sourceType="file" paperSource={null} canReviewDocument={false}
    notices={null} legacy={{ corrections: <p>Corrections</p> }} {...props} />)
}

beforeEach(() => {
  mocks.canDelete = true
  mocks.reextraction = {}
  mocks.previewCheckLibraryRemoval.mockReset().mockResolvedValue({ data: { removed: 2, kept: 1 } })
  mocks.removeCheckFromLibrary.mockReset().mockResolvedValue({ data: { removed: 2, kept: 1 } })
})

describe('CheckDetail: remove the references of this check from the library', () => {
  it('asks first, removes, reports it and leaves the check open', async () => {
    show()
    fireEvent.click(more())
    fireEvent.click(screen.getByRole('menuitem', { name }))
    const dialog = within(screen.getByRole('dialog', { name }))
    expect(await dialog.findByText(/^2 references will be removed\. 1 stays/)).toBeInTheDocument()
    expect(mocks.removeCheckFromLibrary).not.toHaveBeenCalled()
    const submit = dialog.getByRole('button', { name: 'Remove from library' })
    submit.focus()
    fireEvent.click(submit)
    expect(await screen.findByText(/^Removed 2 references of “paper\.pdf”/)).toHaveAttribute('role', 'status')
    expect(mocks.removeCheckFromLibrary).toHaveBeenCalledExactlyOnceWith(40)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(more()).toHaveFocus()
    expect(screen.getByRole('heading', { level: 1, name: 'paper.pdf' })).toBeInTheDocument()
  })

  it('changes nothing when cancelled and returns to the menu button', async () => {
    show()
    fireEvent.click(more())
    fireEvent.click(screen.getByRole('menuitem', { name }))
    const cancel = within(screen.getByRole('dialog', { name })).getByRole('button', { name: 'Cancel' })
    cancel.focus()
    fireEvent.click(cancel)
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(more()).toHaveFocus()
    expect(mocks.removeCheckFromLibrary).not.toHaveBeenCalled()
  })

  it.each([
    ['without the right to delete from the library', () => { mocks.canDelete = false }, {}],
    ['while the check runs', () => {}, { isComplete: false, inProgress: true }],
    ['while open references are checked again', () => { mocks.reextraction = { active: true } }, {}],
  ])('is not offered %s', (_, arrange, props) => {
    arrange()
    show(props)
    fireEvent.click(more())
    expect(screen.getByRole('menuitem', { name: 'Corrections overview' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name })).not.toBeInTheDocument()
  })

  it('is reachable when the check has no other views', () => {
    show({ legacy: {} })
    fireEvent.click(more())
    expect(screen.getAllByRole('menuitem').map(item => item.textContent)).toEqual([name])
  })
})
