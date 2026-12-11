import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import MyFolders from './MyFolders'

const api = vi.hoisted(() => ({
  createFolder: vi.fn(), exportFolderFile: vi.fn(), downloadBlob: vi.fn(), getFolders: vi.fn(), getFolderChecks: vi.fn(),
  moveFolderChecks: vi.fn(), renameFolder: vi.fn(), unlinkFolderCheck: vi.fn(), deleteCheck: vi.fn(),
}))
const ready = { id: 2, paper_title: 'Ready paper', status: 'completed' }
const pending = { id: 3, paper_title: 'Pending paper', status: 'in_progress' }
vi.mock('../../utils/api', () => api)
vi.mock('../../utils/reportDownload', async (original) => ({ ...await original(), downloadBlob: api.downloadBlob }))
vi.mock('../../stores/useHistoryStore', () => ({ useHistoryStore: (select) => select({ history: [ready, pending], deleteCheck: api.deleteCheck }) }))

const click = (name, root = screen) => fireEvent.click(root.getByRole('button', { name }))
const folder = { id: 9, name: 'Course', check_count: 0 }

beforeEach(() => {
  vi.resetAllMocks()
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
    click('New folder', modal)
    expect(await screen.findByText('Private note: Private')).toBeInTheDocument()
    expect(api.createFolder).toHaveBeenCalledWith({ name: 'Course', term: 'Winter', note: 'Private' })
  })

  it('moves completed checks and unlinks them without deleting them', async () => {
    let rows = []
    api.getFolderChecks.mockImplementation(async () => ({ data: rows }))
    api.moveFolderChecks.mockImplementation(async () => { rows = [ready] })
    api.unlinkFolderCheck.mockImplementation(async () => { rows = [] })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course (0)' }))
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
    fireEvent.click(await screen.findByRole('button', { name: 'Course (0)' }))
    await screen.findByRole('button', { name: 'Ready paper' })
    fireEvent.click(screen.getByLabelText('Actions for Ready paper'))
    click('Remove from folder')
    expect(await screen.findByText('Loading checks…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Ready paper' })).not.toBeInTheDocument()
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
    fireEvent.click(await screen.findByRole('button', { name: 'Course (0)' }))
    await screen.findByRole('button', { name: 'Ready paper' })
    click('Export results')
    const modal = within(screen.getByRole('dialog'))
    fireEvent.click(modal.getByRole('radio', { name: 'Word' }))
    click('Export results', modal)
    await waitFor(() => expect(api.downloadBlob).toHaveBeenCalledWith(blob, 'Course.docx'))
    expect(api.exportFolderFile).toHaveBeenCalledWith(9, 'docx')
  })

  it('keeps rename open after a failed request', async () => {
    api.renameFolder.mockRejectedValue({ response: { data: { detail: 'Folder not found' } } })
    render(<MyFolders />)
    fireEvent.click(await screen.findByRole('button', { name: 'Course (0)' }))
    click('Rename folder')
    const modal = within(screen.getByRole('dialog'))
    fireEvent.change(modal.getByLabelText('Folder name'), { target: { value: 'New name' } })
    click('Rename folder', modal)
    expect(await modal.findByText('Folder not found')).toHaveAttribute('role', 'alert')
  })
})
