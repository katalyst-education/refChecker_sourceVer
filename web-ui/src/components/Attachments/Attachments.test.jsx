import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import useCheckAttachments from '../../hooks/useCheckAttachments'
import { useRefusedReferenceFiles } from '../../stores/useRefusedReferenceFiles'
import { zipFile } from '../../test/zipFile'
import CheckAttachments from './CheckAttachments'
import ReferenceFiles from './ReferenceFiles'
import StartAttachments from './StartAttachments'

const api = vi.hoisted(() => ({
  getCheckAttachments: vi.fn(), addCheckAttachments: vi.fn(), removeCheckAttachment: vi.fn(), assignCheckAttachment: vi.fn(),
  checkAttachmentUrl: (check, id, { download = false } = {}) => '/files/' + check + '/' + id + (download ? '?download=true' : ''),
}))
vi.mock('../../utils/api', () => api)

const rows = [1, 2, 3].map(number => ({
  id: 'uid:r' + number, raw: { ref_uid: 'r' + number }, ref: { title: 'Paper ' + number }, label: { grid: '[' + number + ']' },
}))
const LIMITS = { files: 100, file_bytes: 25 * 1024 * 1024, total_bytes: 500 * 1024 * 1024 }
const entry = (id, state, extra = {}) => ({
  id, name: 'file_' + id + '.pdf', type: 'PDF', size: 1024 * id, archive: null,
  reference: ['assigned', 'chosen'].includes(state) ? 'r1' : null,
  match: { state, reason: 'Because of ' + state + '.', candidates: ['assigned', 'uncertain'].includes(state) ? ['r1'] : state === 'several' ? ['r1', 'r3'] : [] },
  ...extra,
})
const serve = files => api.getCheckAttachments.mockResolvedValue({ data: { files, limits: LIMITS } })

function Check({ selected = rows[0], revision = 'done' }) {
  const attachments = useCheckAttachments(40, revision)
  return <><CheckAttachments checkId={40} attachments={attachments} rows={rows} /><ReferenceFiles checkId={40} files={attachments.files} row={selected} /></>
}
const openDialog = async () => {
  const button = await screen.findByRole('button', { name: /^Reference files \(/ })
  button.focus()
  fireEvent.click(button)
  return within(screen.getByRole('dialog', { name: 'Reference files' }))
}
const itemOf = (dialog, name) => within(dialog.getByText(name).closest('li'))

beforeEach(() => {
  vi.resetAllMocks()
  Object.assign(HTMLDialogElement.prototype, {
    showModal() { this.setAttribute('open', '') },
    close() { this.removeAttribute('open') },
  })
  useRefusedReferenceFiles.setState({ byCheck: {} })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  delete HTMLDialogElement.prototype.showModal
  delete HTMLDialogElement.prototype.close
})

describe('Reference files of a check', () => {
  it('counts the files and explains every assignment in the dialog', async () => {
    serve([entry(1, 'assigned'), entry(2, 'uncertain'), entry(3, 'several'), entry(4, 'none'), entry(5, 'chosen'), entry(6, 'reading')])
    render(<Check />)
    const dialog = await openDialog()
    expect(screen.getByRole('button', { name: 'Reference files (6)' })).toBeInTheDocument()
    expect(dialog.getByText('6 files · 21 KB · 2 assigned to a reference')).toBeInTheDocument()
    expect(dialog.getByText('Up to 25 MB per file and 100 files per check.', { exact: false })).toBeInTheDocument()
    expect(dialog.getByText('Not used for verification yet.')).toBeInTheDocument()
    expect(itemOf(dialog, 'file_1.pdf').getByRole('combobox', { name: 'Reference of file_1.pdf' })).toHaveValue('r1')
    expect(itemOf(dialog, 'file_1.pdf').getByText('Assigned automatically. Because of assigned.')).toBeInTheDocument()
    expect(itemOf(dialog, 'file_2.pdf').getByRole('combobox')).toHaveValue('')
    expect(itemOf(dialog, 'file_2.pdf').getByText('Match uncertain:')).toBeInTheDocument()
    expect(itemOf(dialog, 'file_3.pdf').getByText('Because of several. [1], [3]. Choose one.')).toBeInTheDocument()
    expect(itemOf(dialog, 'file_4.pdf').getByText('Because of none.')).toBeInTheDocument()
    expect(itemOf(dialog, 'file_6.pdf').getByRole('combobox')).toBeDisabled()
  })

  it('puts the focus on a button that can be seen, not on the hidden file field', async () => {
    serve([entry(1, 'assigned')])
    render(<Check />)
    const dialog = await openDialog()
    expect(dialog.getByRole('button', { name: 'choose from your computer' })).toHaveFocus()
  })

  it('waits while the reference list changes and then asks once', async () => {
    serve([entry(1, 'assigned')])
    const { rerender } = render(<Check />)
    await screen.findByRole('button', { name: /^Reference files \(/ })
    api.getCheckAttachments.mockClear()
    serve([entry(1, 'none')])
    rerender(<Check revision={null} />)
    await act(async () => {})
    expect(api.getCheckAttachments).not.toHaveBeenCalled()
    rerender(<Check revision="done, one less" />)
    const dialog = await openDialog()
    await act(async () => {})
    expect(api.getCheckAttachments).toHaveBeenCalledTimes(1)
    expect(dialog.getByText('Because of none.')).toBeInTheDocument()
    expect(dialog.getByText('0 assigned to a reference', { exact: false })).toBeInTheDocument()
  })

  it('applies an uncertain match only when the user confirms it', async () => {
    serve([entry(2, 'uncertain')])
    render(<Check />)
    const dialog = await openDialog()
    expect(screen.queryByRole('region', { name: 'Reference files of [1]' })).not.toBeInTheDocument()
    api.assignCheckAttachment.mockResolvedValue({ data: {} })
    serve([entry(2, 'chosen')])
    fireEvent.click(dialog.getByRole('button', { name: 'Confirm [1] for file_2.pdf' }))
    await waitFor(() => expect(api.assignCheckAttachment).toHaveBeenCalledWith(40, 2, 'r1'))
    expect(await screen.findByRole('region', { name: 'Reference files of [1]' })).toBeInTheDocument()
    expect(dialog.getByRole('combobox')).toHaveFocus()
    expect(dialog.queryByText('Match uncertain:')).not.toBeInTheDocument()
  })

  it('changes and clears an assignment', async () => {
    serve([entry(1, 'assigned')])
    api.assignCheckAttachment.mockResolvedValue({ data: {} })
    render(<Check />)
    const select = (await openDialog()).getByRole('combobox')
    fireEvent.focus(select)
    expect(within(select).getAllByRole('option').map(option => option.textContent)).toEqual(['Not assigned', '[1] Paper 1', '[2] Paper 2', '[3] Paper 3'])
    fireEvent.change(select, { target: { value: 'r2' } })
    fireEvent.change(select, { target: { value: '' } })
    await waitFor(() => expect(api.assignCheckAttachment.mock.calls).toEqual([[40, 1, 'r2'], [40, 1, null]]))
  })

  it('says why an assignment failed and shows what is stored', async () => {
    serve([entry(1, 'assigned')])
    api.assignCheckAttachment.mockRejectedValue({ response: { status: 422, data: { detail: 'This reference is not in the list of the check.' } } })
    render(<Check />)
    const dialog = await openDialog()
    fireEvent.focus(dialog.getByRole('combobox'))
    fireEvent.change(dialog.getByRole('combobox'), { target: { value: 'r2' } })
    expect(await dialog.findByRole('alert')).toHaveTextContent('The assignment could not be saved. This reference is not in the list of the check.')
    expect(dialog.getByRole('combobox')).toHaveValue('r1')
  })

  it('removes a file only after a question and keeps the focus in the dialog', async () => {
    serve([entry(1, 'assigned'), entry(2, 'none')])
    api.removeCheckAttachment.mockResolvedValue({ data: '' })
    render(<Check />)
    const dialog = await openDialog()
    dialog.getByRole('button', { name: 'Remove file_1.pdf' }).focus()
    fireEvent.click(dialog.getByRole('button', { name: 'Remove file_1.pdf' }))
    expect(api.removeCheckAttachment).not.toHaveBeenCalled()
    serve([entry(2, 'none')])
    const question = within(screen.getByRole('dialog', { name: 'Remove reference file' }))
    fireEvent.click(question.getByRole('button', { name: 'Remove file' }))
    await waitFor(() => expect(dialog.queryByText('file_1.pdf')).not.toBeInTheDocument())
    expect(api.removeCheckAttachment).toHaveBeenCalledWith(40, 1)
    await waitFor(() => expect(dialog.getByRole('button', { name: 'choose from your computer' })).toHaveFocus())
    expect(screen.getByRole('button', { name: 'Reference files (1)' })).toBeInTheDocument()
  })

  it('adds files later and reports the refused ones', async () => {
    serve([])
    api.addCheckAttachments.mockResolvedValue({ data: { added: 1, rejected: [{ name: 'data.xlsx', archive: 'more.zip', reason: 'Only PDF, DOCX and HTML files can be attached.' }] } })
    render(<Check />)
    const dialog = await openDialog()
    serve([entry(7, 'assigned')])
    fireEvent.change(dialog.getByLabelText('Choose reference files'), { target: { files: [new File(['x'], 'more.zip')] } })
    const alert = await dialog.findByRole('alert')
    expect(alert).toHaveTextContent('1 file in more.zip was not added')
    expect(alert).toHaveTextContent('data.xlsx: Only PDF, DOCX and HTML files can be attached.')
    expect(api.addCheckAttachments.mock.calls[0][1].getAll('reference_files')[0].name).toBe('more.zip')
    expect(dialog.getByText('file_7.pdf')).toBeInTheDocument()
    fireEvent.click(dialog.getByRole('button', { name: 'Dismiss' }))
    expect(dialog.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows files that were refused at the start without being asked', async () => {
    serve([])
    useRefusedReferenceFiles.getState().report(40, [{ name: 'fake.pdf', archive: null, reason: 'The file is not a valid PDF file.' }])
    render(<Check />)
    const dialog = within(await screen.findByRole('dialog', { name: 'Reference files' }))
    expect(dialog.getByRole('alert')).toHaveTextContent('fake.pdf: The file is not a valid PDF file.')
    fireEvent.click(dialog.getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(useRefusedReferenceFiles.getState().byCheck).toEqual({})
  })

  it('stays hidden for a reader who may not see the files', async () => {
    api.getCheckAttachments.mockRejectedValue({ response: { status: 404 } })
    const { container } = render(<Check />)
    await waitFor(() => expect(api.getCheckAttachments).toHaveBeenCalled())
    expect(container).toBeEmptyDOMElement()
  })

  it('asks again while files are read and when the references change', async () => {
    vi.useFakeTimers()
    serve([entry(1, 'reading')])
    const view = render(<Check />)
    await act(() => vi.advanceTimersByTimeAsync(0))
    serve([entry(1, 'assigned')])
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(screen.getByRole('region', { name: 'Reference files of [1]' })).toBeInTheDocument()
    const calls = api.getCheckAttachments.mock.calls.length
    await act(() => vi.advanceTimersByTimeAsync(5000))
    expect(api.getCheckAttachments).toHaveBeenCalledTimes(calls)
    serve([entry(1, 'none')])
    view.rerender(<Check revision="reference removed" />)
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.queryByRole('region')).not.toBeInTheDocument()
  })

  it('waits for a slow answer instead of asking over it', async () => {
    vi.useFakeTimers()
    let state = 'reading'
    api.getCheckAttachments.mockImplementation(() => new Promise(resolve => {
      setTimeout(() => resolve({ data: { files: [entry(1, state)], limits: LIMITS } }), 3000)
    }))
    render(<Check />)
    await act(() => vi.advanceTimersByTimeAsync(3000))
    state = 'assigned'
    await act(() => vi.advanceTimersByTimeAsync(4100))
    expect(screen.getByRole('region', { name: 'Reference files of [1]' })).toBeInTheDocument()
    expect(api.getCheckAttachments).toHaveBeenCalledTimes(2)
  })

  it('stores quick changes in their order and shows the last one at once', async () => {
    serve([entry(1, 'assigned')])
    const answers = []
    api.assignCheckAttachment.mockImplementation(() => new Promise(resolve => { answers.push(() => resolve({ data: {} })) }))
    render(<Check />)
    const select = (await openDialog()).getByRole('combobox')
    fireEvent.focus(select)
    fireEvent.change(select, { target: { value: 'r2' } })
    fireEvent.change(select, { target: { value: 'r3' } })
    expect(select).toHaveValue('r3')
    await waitFor(() => expect(api.assignCheckAttachment).toHaveBeenCalledTimes(1))
    serve([{ ...entry(1, 'chosen'), reference: 'r2' }])
    await act(async () => answers[0]())
    await waitFor(() => expect(api.assignCheckAttachment.mock.calls).toEqual([[40, 1, 'r2'], [40, 1, 'r3']]))
    expect(select).toHaveValue('r3')
    serve([{ ...entry(1, 'chosen'), reference: 'r3' }])
    await act(async () => answers[1]())
    await waitFor(() => expect(screen.queryByText('Saving…')).not.toBeInTheDocument())
    expect(select).toHaveValue('r3')
  })

  it('does not make a choice wait for an upload', async () => {
    serve([entry(1, 'assigned')])
    let finishUpload
    api.addCheckAttachments.mockReturnValue(new Promise(resolve => { finishUpload = resolve }))
    api.assignCheckAttachment.mockResolvedValue({ data: {} })
    render(<Check />)
    const dialog = await openDialog()
    fireEvent.change(dialog.getByLabelText('Choose reference files'), { target: { files: [new File(['x'], 'large.pdf')] } })
    fireEvent.focus(dialog.getByRole('combobox'))
    fireEvent.change(dialog.getByRole('combobox'), { target: { value: 'r2' } })
    await waitFor(() => expect(api.assignCheckAttachment).toHaveBeenCalledWith(40, 1, 'r2'))
    await act(async () => finishUpload({ data: { added: 1, rejected: [] } }))
  })

  it('keeps showing a stored choice when the list cannot be loaded again', async () => {
    serve([entry(1, 'assigned')])
    api.assignCheckAttachment.mockResolvedValue({ data: {} })
    render(<Check />)
    const select = (await openDialog()).getByRole('combobox')
    api.getCheckAttachments.mockRejectedValue(new Error('Network Error'))
    fireEvent.focus(select)
    fireEvent.change(select, { target: { value: 'r2' } })
    await waitFor(() => expect(screen.queryByText('Saving…')).not.toBeInTheDocument())
    expect(select).toHaveValue('r2')
  })

  it('ignores an answer that a newer one has overtaken', async () => {
    let answerFirst
    api.getCheckAttachments.mockReturnValueOnce(new Promise(resolve => { answerFirst = resolve }))
    const view = render(<Check />)
    serve([entry(1, 'none'), entry(2, 'none')])
    view.rerender(<Check revision="newer" />)
    await screen.findByRole('button', { name: 'Reference files (2)' })
    await act(async () => answerFirst({ data: { files: [], limits: LIMITS } }))
    expect(screen.getByRole('button', { name: 'Reference files (2)' })).toBeInTheDocument()
  })
})

describe('Files of the selected reference', () => {
  const files = [entry(1, 'assigned'), entry(2, 'chosen', { name: 'page.html', type: 'HTML' }), entry(3, 'uncertain')]

  it('shows every file that belongs to it, and opens only a PDF', () => {
    render(<ReferenceFiles checkId={40} files={files} row={rows[0]} />)
    const block = within(screen.getByRole('region', { name: 'Reference files of [1]' }))
    expect(block.getByRole('heading')).toHaveTextContent('Reference files · [1]')
    expect(block.getByText('PDF · 1 KB')).toBeInTheDocument()
    expect(block.getAllByRole('link').map(link => [link.getAttribute('aria-label'), link.getAttribute('href')])).toEqual([
      ['Open file_1.pdf', '/files/40/1'], ['Download file_1.pdf', '/files/40/1?download=true'], ['Download page.html', '/files/40/2?download=true']])
    expect(block.getByText('Not used for verification yet.')).toBeInTheDocument()
  })

  it.each([[rows[1]], [null], [{ ...rows[0], raw: {} }]])('shows nothing without a file', row => {
    const { container } = render(<ReferenceFiles checkId={40} files={files} row={row} />)
    expect(container).toBeEmptyDOMElement()
  })
})

describe('Reference files of a new check', () => {
  function Start() {
    const [draft, setDraft] = useState([])
    return <div onDrop={() => { throw new Error('The page behind the dialog got the drop') }}><StartAttachments draft={draft} onChange={setDraft} /></div>
  }

  it('lists a dropped ZIP, names the refused file and removes one without a question', async () => {
    render(<Start />)
    expect(screen.getByText('Reference files (optional)')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Attach files' }))
    const node = screen.getByRole('dialog', { name: 'Reference files' })
    const dialog = within(node)
    const files = [zipFile('sources.zip', { 'a.pdf': 'a', 'b.docx': 'b', 'data.xlsx': 'c' })]
    fireEvent.drop(node, { dataTransfer: { files } })
    expect(await dialog.findByText('2 files · 2 Bytes')).toBeInTheDocument()
    expect(dialog.getByRole('alert')).toHaveTextContent('1 file in sources.zip was not added')
    expect(dialog.queryByRole('combobox')).not.toBeInTheDocument()
    fireEvent.click(dialog.getByRole('button', { name: 'Remove a.pdf' }))
    expect(dialog.getByText('1 file · 1 Bytes')).toBeInTheDocument()
    fireEvent.click(dialog.getByRole('button', { name: 'Done' }))
    expect(screen.getByText('1 reference file · 1 Bytes')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Manage files' })).toBeInTheDocument()
  })
})
