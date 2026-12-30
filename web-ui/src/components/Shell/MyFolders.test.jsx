import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expectHeadingOutline } from '../../test/headingOutline'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MyFolders from './MyFolders'

const api = vi.hoisted(() => ({
  createFolder: vi.fn(), exportFolderFile: vi.fn(), downloadBlob: vi.fn(), getFolders: vi.fn(), getFolderChecks: vi.fn(),
  moveFolderChecks: vi.fn(), renameFolder: vi.fn(), unlinkFolderCheck: vi.fn(), deleteCheck: vi.fn(),
}))
const ready = { id: 2, paper_title: 'Ready paper', status: 'completed' }
const checked = (id, title, statuses) => ({
  id, paper_title: title, status: 'completed', total_refs: statuses.length,
  results: statuses.map(status => ({ status, errors: status === 'unverified' ? [{ error_type: 'unverified' }] : [], warnings: status === 'warning' ? [{ warning_type: 'year' }] : [] })),
})
const history = { items: null }
const pending = { id: 3, paper_title: 'Pending paper', status: 'in_progress' }
vi.mock('../../utils/api', () => api)
vi.mock('../../utils/reportDownload', async (original) => ({ ...await original(), downloadBlob: api.downloadBlob }))
vi.mock('../../stores/useHistoryStore', () => ({ useHistoryStore: (select) => select({ history: history.items || [ready, pending], deleteCheck: api.deleteCheck }) }))

const click = (name, root = screen) => fireEvent.click(root.getByRole('button', { name }))
const folder = { id: 9, name: 'Course', check_count: 0 }

beforeEach(() => {
  vi.resetAllMocks()
  history.items = null
  Object.assign(HTMLDialogElement.prototype, {
    showModal() { this.setAttribute('open', '') },
    close() { this.removeAttribute('open') },
  })
  api.getFolders.mockResolvedValue({ data: [folder] })
  api.getFolderChecks.mockResolvedValue({ data: [] })
})

afterEach(() => {
  cleanup()
  delete HTMLDialogElement.prototype.showModal
  delete HTMLDialogElement.prototype.close
})

describe('My folders', () => {
  it('files a Recent check in the explicitly selected destination', async () => {
    api.moveFolderChecks.mockResolvedValue()
    render(<MyFolders recentToFile={{ check: ready }} />)
    const modal = within(await screen.findByRole('dialog'))
    const destination = await modal.findByLabelText('Destination folder')
    expect(modal.getByRole('button', { name: 'Add to folder' })).toBeDisabled()
    fireEvent.change(destination, { target: { value: '9' } })
    click('Add to folder', modal)
    await waitFor(() => expect(api.moveFolderChecks).toHaveBeenCalledWith(9, [2]))
    expect(api.deleteCheck).not.toHaveBeenCalled()
  })

  it('says before deleting a check that its file is deleted too', async () => {
    api.getFolderChecks.mockResolvedValue({ data: [ready] })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    fireEvent.click(await screen.findByLabelText('Actions for Ready paper'))
    click('Delete check')
    const modal = within(screen.getByRole('dialog'))
    expect(modal.getByText(/An uploaded file or pasted text is deleted too, unless another check uses it. This cannot be undone/)).toBeInTheDocument()
    click('Delete check', modal)
    await waitFor(() => expect(api.deleteCheck).toHaveBeenCalledWith(2))
  })

  it('creates a folder with an optional semester and private note', async () => {
    api.getFolders.mockResolvedValueOnce({ data: [] }).mockResolvedValue({ data: [{ ...folder, term: 'Winter', note: 'Private' }] })
    api.createFolder.mockResolvedValue({ data: folder })
    render(<MyFolders />)
    expect(await screen.findByText(/No folders yet/)).toBeInTheDocument()
    click('New folder')
    const modal = within(screen.getByRole('dialog'))
    fireEvent.change(modal.getByLabelText('Folder name'), { target: { value: ' Course ' } })
    fireEvent.change(modal.getByLabelText('Semester (optional)'), { target: { value: 'Winter' } })
    fireEvent.change(modal.getByLabelText('Private note (optional)'), { target: { value: 'Private' } })
    expect(modal.queryByRole('button', { name: 'New folder' })).toBeNull()
    click('Create folder', modal)
    expect(await screen.findByText('Private note: Private')).toBeInTheDocument()
    expect(api.createFolder).toHaveBeenCalledWith({ name: 'Course', term: 'Winter', note: 'Private' })
  })

  it('moves completed checks and unlinks them without deleting them', async () => {
    let rows = []
    api.getFolderChecks.mockImplementation(async () => ({ data: rows }))
    api.moveFolderChecks.mockImplementation(async () => { rows = [ready] })
    api.unlinkFolderCheck.mockImplementation(async () => { rows = [] })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    await screen.findByText(/No checks in this folder/)
    click('Add documents')
    const modal = within(screen.getByRole('dialog'))
    expect(modal.getByRole('checkbox', { name: /Pending paper/ })).toBeDisabled()
    fireEvent.click(modal.getByRole('checkbox', { name: 'Ready paper' }))
    click('Add documents', modal)
    expect(await screen.findByRole('button', { name: 'Ready paper' })).toBeInTheDocument()
    expect(api.moveFolderChecks).toHaveBeenCalledWith(9, [2])
    fireEvent.click(screen.getByLabelText('Actions for Ready paper'))
    click('Remove from folder')
    await waitFor(() => expect(api.unlinkFolderCheck).toHaveBeenCalledWith(9, 2))
    expect(await screen.findByText(/No checks in this folder/)).toBeInTheDocument()
    expect(api.deleteCheck).not.toHaveBeenCalled()
  })

  it('does not render a removed membership while refresh is delayed or fails', async () => {
    let rejectRefresh
    api.getFolderChecks.mockResolvedValueOnce({ data: [ready] }).mockImplementationOnce(() =>
      new Promise((_resolve, reject) => { rejectRefresh = reject }))
    api.unlinkFolderCheck.mockResolvedValue()
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    await screen.findByRole('button', { name: 'Ready paper' })
    fireEvent.click(screen.getByLabelText('Actions for Ready paper'))
    click('Remove from folder')
    expect(await screen.findByText('Loading checks…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ready paper' })).not.toBeInTheDocument()
    // The loading state can render before the delayed refresh request starts.
    await waitFor(() => expect(rejectRefresh).toBeTypeOf('function'))
    rejectRefresh(new Error('offline'))
    expect(await screen.findByRole('alert')).toHaveTextContent('The request failed')
    expect(screen.queryByRole('button', { name: 'Ready paper' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Course' })).toHaveFocus()
  })

  it('downloads the chosen folder report format', async () => {
    const blob = new Blob(['folder report'])
    api.getFolderChecks.mockResolvedValue({ data: [ready] })
    api.exportFolderFile.mockResolvedValue({ data: blob })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    await screen.findByRole('button', { name: 'Ready paper' })
    click('Export results')
    const modal = within(screen.getByRole('dialog'))
    fireEvent.click(modal.getByRole('radio', { name: 'Word' }))
    click('Export results', modal)
    await waitFor(() => expect(api.downloadBlob).toHaveBeenCalledWith(blob, 'Course.docx'))
    expect(api.exportFolderFile).toHaveBeenCalledWith(9, 'docx')
  })

  it('titles the page with an h1 and offers the head action only when folders exist', async () => {
    render(<MyFolders />)
    const title = screen.getByRole('heading', { level: 1, name: 'My folders' })
    expect(title).toHaveFocus()
    expect(screen.getAllByRole('heading', { level: 1 })).toEqual([title])
    expect(await screen.findByText('1 folder')).toBeInTheDocument()
    expect(screen.getByText('Each square is one reference:').parentElement).toHaveTextContent('Each square is one reference:VerifiedCorrectedWarningErrorUnverified')
    expect(screen.getAllByRole('button', { name: 'New folder' })).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Course' })).toHaveAccessibleDescription('0 documents')
    expect(screen.getByRole('heading', { level: 2, name: 'Course' })).toBeInTheDocument()
    expectHeadingOutline()
  })

  it('shows the empty panel with its own action and no list', async () => {
    api.getFolders.mockResolvedValue({ data: [] })
    render(<MyFolders />)
    expect(await screen.findByRole('heading', { level: 2, name: 'No folders yet' })).toBeInTheDocument()
    expectHeadingOutline()
    expect(screen.getByText('Create a folder for a course or a seminar, then add documents to it or move checks you already ran.')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'New folder' })).toHaveLength(1)
    expect(screen.queryByRole('list', { name: 'Folders' })).not.toBeInTheDocument()
    expect(screen.queryByText('Each square is one reference:')).not.toBeInTheDocument()
  })

  it('opens and closes a folder from its row', async () => {
    api.getFolders.mockResolvedValue({ data: [{ ...folder, term: 'Winter term 2026/27', check_count: 1 }, { id: 10, name: 'Other', check_count: 0 }] })
    api.getFolderChecks.mockResolvedValue({ data: [ready] })
    render(<MyFolders />)
    const toggle = await screen.findByRole('button', { name: 'Course' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(toggle).toHaveAccessibleDescription('Winter term 2026/27 · 1 document')
    expect(screen.getByText('2 folders')).toBeInTheDocument()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(await screen.findByText('Documents, the ones that need you first')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Other' })).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Documents, the ones that need you first')).not.toBeInTheDocument()
  })

  it('summarises documents from their Recent entries and lists the ones needing attention first', async () => {
    const fine = checked(5, 'Fine.pdf', ['verified', 'verified'])
    const missing = checked(6, 'Missing.pdf', ['verified', 'unverified', 'unverified'])
    const questions = checked(7, 'Questions.pdf', ['verified', 'warning'])
    history.items = [fine, missing, questions]
    api.getFolders.mockResolvedValue({ data: [{ ...folder, check_count: 3 }] })
    api.getFolderChecks.mockResolvedValue({ data: [fine, questions, missing].map(({ id, paper_title, status, total_refs }) => ({ id, paper_title, status, total_refs })) })
    const onOpenCheck = vi.fn()
    render(<MyFolders onOpenCheck={onOpenCheck} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    const rows = within(await screen.findByRole('list', { name: 'Folder checks' })).getAllByRole('listitem')
    expect(rows.map(row => within(row).getAllByRole('button')[0].textContent)).toEqual(['Missing.pdf', 'Questions.pdf', 'Fine.pdf'])
    expect(within(rows[0]).getByText('2 references likely don’t exist.')).toBeInTheDocument()
    expect(within(rows[0]).getByText('3 references')).toBeInTheDocument()
    expect(within(rows[0]).getByRole('img', { name: '3 references: 1 verified, 2 unverified' })).toBeInTheDocument()
    expect(within(rows[1]).getByText('1 question for you.')).toBeInTheDocument()
    expect(within(rows[2]).getByText('All good.')).toBeInTheDocument()
    const folderRow = screen.getByRole('button', { name: 'Course' }).closest('.sv-folder__row')
    expect(within(folderRow).getByRole('img', { name: '7 references: 1 warning, 4 verified, 2 unverified' })).toBeInTheDocument()
    expect(within(folderRow).getByText('1 question for you.')).toBeInTheDocument()
    fireEvent.click(within(rows[0]).getByRole('button', { name: 'Missing.pdf' }))
    expect(onOpenCheck).toHaveBeenCalledWith(6)
  })

  it('does not invent a result for a document that is not among the Recent checks', async () => {
    history.items = []
    api.getFolders.mockResolvedValue({ data: [{ ...folder, check_count: 1 }] })
    api.getFolderChecks.mockResolvedValue({ data: [{ id: 40, paper_title: 'Old.pdf', status: 'completed', total_refs: 12 }] })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    const row = within(await screen.findByRole('list', { name: 'Folder checks' })).getByRole('listitem')
    expect(within(row).getByText('12 references')).toBeInTheDocument()
    expect(within(row).queryByRole('img')).not.toBeInTheDocument()
    expect(within(row).queryByText(/All good|question|exist/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Course' }).closest('.sv-folder__row').querySelector('.sv-strip')).toBeNull()
  })

  it('keeps rename open after a failed request', async () => {
    api.renameFolder.mockRejectedValue({ response: { data: { detail: 'Folder not found' } } })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course' }))
    click('Rename folder')
    const modal = within(screen.getByRole('dialog'))
    fireEvent.change(modal.getByLabelText('Folder name'), { target: { value: 'New name' } })
    click('Rename folder', modal)
    expect(await modal.findByText('Folder not found')).toHaveAttribute('role', 'alert')
  })
})
