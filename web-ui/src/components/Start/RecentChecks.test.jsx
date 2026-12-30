import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import RecentChecks from './RecentChecks'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useCheckStore } from '../../stores/useCheckStore'
import { useDatabaseHealthStore } from '../../stores/useDatabaseHealthStore'
import { useConfigStore } from '../../stores/useConfigStore'
import { useKeyStore } from '../../stores/useKeyStore'

const api = vi.hoisted(() => ({
  getFolders: vi.fn(), moveFolderChecks: vi.fn(), createFolder: vi.fn(), recheck: vi.fn(), recheckBatch: vi.fn(),
  cancelBatch: vi.fn(), cancelCheck: vi.fn(), updateBatchLabel: vi.fn(), getBatch: vi.fn(),
}))
vi.mock('../../utils/api', async load => ({ ...await load(), ...api }))

const ref = (status, extra = {}) => ({ status, errors: [], warnings: [], ...extra })
const paper = {
  id: 8, paper_title: 'Fixture paper', source_type: 'file', status: 'completed', timestamp: new Date(Date.now() - 5 * 60000).toISOString(),
  total_refs: 4, results: [ref('verified'), ref('verified'), ref('warning', { warnings: [{ warning_type: 'year' }] }), ref('unverified', { errors: [{ error_type: 'unverified' }] })],
}
const pasted = { id: 9, paper_title: 'Pasted text', source_type: 'text', status: 'in_progress', session_id: 's9', total_refs: 3, processed_refs: 1, results: [ref('verified'), ref('pending'), ref('pending')], timestamp: new Date().toISOString() }
const child = (id) => ({ id, paper_title: 'Doc ' + id, batch_id: 'b1', batch_label: 'Semester theses', source_type: 'file', status: 'completed', total_refs: 1, results: [ref('verified')], timestamp: new Date().toISOString() })

const actions = {}
beforeEach(() => {
  Object.values(api).forEach(fn => fn.mockReset())
  api.getFolders.mockResolvedValue({ data: [{ id: 4, name: 'Course', check_count: 2 }] })
  api.moveFolderChecks.mockResolvedValue({ data: { moved: 1 } })
  Object.assign(actions, {
    selectCheck: vi.fn(), selectBatch: vi.fn(), deleteCheck: vi.fn(() => Promise.resolve()), fetchHistory: vi.fn(() => Promise.resolve()),
    updateLabel: vi.fn(() => Promise.resolve()), addToHistory: vi.fn(),
  })
  useHistoryStore.setState({ history: [pasted, paper, child(21), child(22)], isLoading: false, error: null, selectedCheckId: -1, selectedCheck: null, ...actions })
  useCheckStore.setState({ currentCheckId: null, status: 'idle', references: [], stats: null, registerSession: vi.fn() })
})

const row = (name) => screen.getByRole('button', { name }).closest('li')
const openMenu = (title) => {
  fireEvent.click(screen.getByRole('button', { name: 'More actions for ' + title }))
  return screen.getByRole('menu', { name: 'Actions for ' + title })
}

describe('Recent checks list', () => {
  it('shows the legend and one row per check or batch with strip, meta and status', () => {
    render(<RecentChecks />)
    expect(screen.getByRole('heading', { name: 'Recent checks' })).toBeVisible()
    expect(screen.getByText('Each square is one reference:')).toBeVisible()
    expect(screen.getAllByRole('listitem').filter(item => item.classList.contains('sv-recent__row'))).toHaveLength(3)

    const fixture = row('Fixture paper')
    expect(fixture.querySelector('.sv-recent__meta')).toHaveTextContent('Uploaded · 5 min ago')
    expect(within(fixture).getByRole('img')).toHaveAccessibleName('4 references: 1 warning, 2 verified, 1 unverified')
    expect([...fixture.querySelectorAll('.sv-square')].map(square => square.dataset.status)).toEqual(['warning', 'verified', 'verified', 'unverified'])
    expect(within(fixture).getByText('1 question for you.')).toBeVisible()
    expect(fixture).toHaveClass('sv-recent__row--questions')

    const running = row('Pasted text')
    expect(within(running).getByText('Checking, 1 of 3')).toBeVisible()
    expect(running.querySelectorAll('.sv-square[data-status="pending"]')).toHaveLength(2)

    const batch = row('Semester theses')
    expect(batch.querySelector('.sv-recent__meta')).toHaveTextContent(/^Bulk · just now$/)
    expect(within(batch).getByText('All good.')).toBeVisible()
    expect(within(batch).getByText('2 documents · 2 verified')).toBeVisible()
  })

  it('marks checks whose reference list may be incomplete', () => {
    const lost = { missing_entries: 1, total_entries: 5 }
    useHistoryStore.setState({ history: [{ ...paper, incomplete_extraction: lost }, { ...pasted, incomplete_extraction: null },
      { ...child(21), incomplete_extraction: lost }, { ...child(22), incomplete_extraction: lost }] })
    render(<RecentChecks />)

    expect(within(row('Fixture paper')).getByText('List may be incomplete')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Fixture paper' })).toHaveAccessibleDescription(/List may be incomplete$/)
    expect(within(row('Pasted text')).queryByText(/may be incomplete/)).toBeNull()
    expect(within(row('Semester theses')).getByText('2 lists may be incomplete')).toBeVisible()
  })

  it('shows a corrected square and status on a cold history row without opening it', () => {
    useHistoryStore.setState({ history: [{ ...paper, total_refs: 1, results: [ref('verified', { correction_applied: true })] }] })
    render(<RecentChecks />)

    const fixture = row('Fixture paper')
    expect(within(fixture).getByRole('img')).toHaveAccessibleName('1 reference: 1 corrected')
    expect(fixture.querySelector('.sv-square')).toHaveAttribute('data-status', 'corrected')
    expect(within(fixture).getByText('1 corrected by you', { exact: true })).toBeVisible()
    expect(actions.selectCheck).not.toHaveBeenCalled()
  })

  it('aggregates corrected and verified squares separately in a cold batch', () => {
    useHistoryStore.setState({ history: [{ ...child(21), results: [ref('verified', { correction_applied: true })] }, child(22)] })
    render(<RecentChecks />)

    const batch = row('Semester theses')
    expect(within(batch).getByRole('img')).toHaveAccessibleName('2 references: 1 corrected, 1 verified')
    expect(within(batch).getByText('2 documents · 1 verified · 1 corrected by you', { exact: true })).toBeVisible()
    expect(actions.selectBatch).not.toHaveBeenCalled()
  })

  it('opens a check or a batch from the whole row', () => {
    const onOpenCheck = vi.fn()
    render(<RecentChecks onOpenCheck={onOpenCheck} />)
    fireEvent.click(screen.getByRole('button', { name: 'Fixture paper' }))
    expect(actions.selectCheck).toHaveBeenCalledWith(8)
    fireEvent.click(screen.getByRole('button', { name: 'Semester theses' }))
    expect(actions.selectBatch).toHaveBeenCalledWith('b1')
    expect(onOpenCheck).toHaveBeenCalledTimes(2)
  })

  it('shows the empty state without the legend', () => {
    useHistoryStore.setState({ history: [{ id: -1, placeholder: true, status: 'idle' }] })
    render(<RecentChecks />)
    expect(screen.getByRole('heading', { name: 'No checks yet' })).toBeVisible()
    expect(screen.getByText(/Upload a document above/)).toBeVisible()
    expect(screen.queryByText('Each square is one reference:')).toBeNull()
  })

  it('states the database count of the empty state like the availability panel', () => {
    useHistoryStore.setState({ history: [{ id: -1, placeholder: true, status: 'idle' }] })
    useDatabaseHealthStore.setState({ providers: [
      { provider: 'a', status: 'ok' }, { provider: 'b', status: 'ok' }, { provider: 'c', status: 'failed' }, { provider: 'd', status: 'disabled' },
    ] })
    render(<RecentChecks />)
    expect(screen.getByText(/Upload a document above/)).toHaveTextContent('checked against the configured databases (2 of 3 active sources available)')
    useDatabaseHealthStore.setState({ providers: [] })
  })
})

describe('Recent checks overflow menu', () => {
  it('opens with focus on the first item, moves with arrows and closes with Escape', () => {
    render(<RecentChecks />)
    const menu = openMenu('Fixture paper')
    const items = within(menu).getAllByRole('menuitem')
    expect(items.map(item => item.textContent)).toEqual(['Open check', 'Move to folder', 'Share results', 'Check again', 'Rename', 'Delete check'])
    expect(items[0]).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'ArrowDown' })
    expect(items[1]).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'ArrowUp' })
    fireEvent.keyDown(menu, { key: 'ArrowUp' })
    expect(items[5]).toHaveFocus()
    fireEvent.keyDown(menu, { key: 'Escape' })
    expect(screen.queryByRole('menu')).toBeNull()
    expect(screen.getByRole('button', { name: 'More actions for Fixture paper' })).toHaveFocus()
  })

  it('offers cancel instead of share/check again while a check runs, and disables moving', () => {
    render(<RecentChecks />)
    const menu = openMenu('Pasted text')
    expect(within(menu).getAllByRole('menuitem').map(item => item.textContent)).toEqual(['Open check', 'Move to folder', 'Rename', 'Cancel check', 'Delete check'])
    expect(within(menu).getByRole('menuitem', { name: 'Move to folder' })).toHaveAttribute('aria-disabled', 'true')
  })

  it('moves a check to an existing folder from the submenu', async () => {
    render(<RecentChecks />)
    const menu = openMenu('Fixture paper')
    fireEvent.keyDown(within(menu).getByRole('menuitem', { name: 'Move to folder' }), { key: 'ArrowDown' })
    within(menu).getByRole('menuitem', { name: 'Move to folder' }).focus()
    fireEvent.keyDown(menu, { key: 'ArrowRight' })
    const submenu = screen.getByRole('menu', { name: 'Move to folder' })
    await waitFor(() => expect(api.getFolders).toHaveBeenCalled())
    const course = await within(submenu).findByRole('menuitem', { name: 'Course, 2 checks' })
    // Name and count are separate elements; only the name and a spoken count are announced.
    expect(course.querySelector('.sv-menu__name')).toHaveTextContent(/^Course$/)
    expect(course.querySelector('.sv-menu__count')).toHaveTextContent(/^2$/)
    expect(course.querySelector('.sv-visually-hidden')).toBeNull()
    await waitFor(() => expect(course).toHaveFocus())
    fireEvent.click(course)
    await waitFor(() => expect(api.moveFolderChecks).toHaveBeenCalledWith(4, [8]))
    expect(await screen.findByText('Moved “Fixture paper” to Course.')).toBeVisible()
    expect(screen.queryByRole('menu')).toBeNull()
  })

  // Recent checks load at most 50 rows and a folder request takes at most 100 checks.
  describe('moving a batch to a folder', () => {
    const members = Array.from({ length: 230 }, (_, index) => child(21 + index))
    members[9] = { ...members[9], status: 'in_progress' }
    members[10] = { ...members[10], status: 'error' }
    const completed = members.filter(member => member.status === 'completed').map(member => member.id)
    const openFolders = async () => {
      fireEvent.click(within(openMenu('Semester theses')).getByRole('menuitem', { name: 'Move to folder' }))
      return screen.getByRole('menu', { name: 'Move to folder' })
    }
    const moveToCourse = async () => fireEvent.click(await within(await openFolders()).findByRole('menuitem', { name: 'Course, 2 checks' }))
    const createTheses = async () => {
      fireEvent.click(await within(await openFolders()).findByRole('menuitem', { name: 'New folder…' }))
      const dialog = screen.getByRole('dialog', { name: 'New folder' })
      fireEvent.change(within(dialog).getByLabelText('Folder name'), { target: { value: 'Theses' } })
      fireEvent.click(within(dialog).getByRole('button', { name: 'Create and move' }))
      return dialog
    }
    const notice = () => screen.getByRole('heading', { name: 'Recent checks' }).closest('section').querySelector('.sv-recent__notice')
    // Braces: a function returned from beforeEach would run as its cleanup.
    beforeEach(() => { api.getBatch.mockResolvedValue({ data: { batch_id: 'b1', checks: members } }) })

    it('moves every completed document, also outside the loaded rows, in requests of at most 100', async () => {
      render(<RecentChecks />)
      await moveToCourse()

      expect(await screen.findByText('Moved the 228 completed documents of “Semester theses” to Course.')).toBeVisible()
      expect(api.getBatch).toHaveBeenCalledWith('b1')
      expect(api.moveFolderChecks.mock.calls.map(([folder, ids]) => [folder, ids.length])).toEqual([[4, 100], [4, 100], [4, 28]])
      expect(api.moveFolderChecks.mock.calls.flatMap(([, ids]) => ids)).toEqual(completed)
    })

    it('says how many documents were moved when a later request fails', async () => {
      api.moveFolderChecks.mockResolvedValueOnce({ data: { moved: 100 } }).mockRejectedValueOnce(new Error('Network Error'))
      render(<RecentChecks />)
      await moveToCourse()

      expect(await screen.findByText('Moved 100 of 228 documents of “Semester theses” to Course. The others could not be moved. Try again.')).toBeVisible()
      expect(notice()).toHaveClass('sv-recent__notice--error')
      expect(api.moveFolderChecks).toHaveBeenCalledTimes(2)
    })

    it('reports the reason of the server when nothing could be moved', async () => {
      api.moveFolderChecks.mockRejectedValue({ response: { data: { detail: 'Checks must be owned and completed' } } })
      render(<RecentChecks />)
      await moveToCourse()

      expect(await screen.findByText('Checks must be owned and completed')).toBeVisible()
      expect(notice()).toHaveClass('sv-recent__notice--error')
      expect(api.moveFolderChecks).toHaveBeenCalledTimes(1)
    })

    it.each([
      ['no document of the batch is completed', () => api.getBatch.mockResolvedValue({ data: { batch_id: 'b1', checks: [members[9], members[10]] } }),
        'Only completed checks can be moved to a folder.'],
      ['the documents of the batch cannot be loaded', () => api.getBatch.mockRejectedValue(new Error('Network Error')),
        'The documents of this batch could not be loaded. Try again.'],
    ])('moves nothing and creates no folder when %s', async (_case, arrange, text) => {
      arrange()
      const { unmount } = render(<RecentChecks />)
      await moveToCourse()
      expect(await screen.findByText(text)).toBeVisible()
      unmount()

      render(<RecentChecks />)
      const dialog = await createTheses()
      expect(await within(dialog).findByRole('alert')).toHaveTextContent(text)
      expect(api.createFolder).not.toHaveBeenCalled()
      expect(api.moveFolderChecks).not.toHaveBeenCalled()
    })

    it('does not offer to create the new folder twice when its documents could not be moved', async () => {
      api.createFolder.mockResolvedValue({ data: { id: 11, name: 'Theses' } })
      api.moveFolderChecks.mockResolvedValueOnce({ data: { moved: 100 } }).mockRejectedValueOnce(new Error('Network Error'))
      render(<RecentChecks />)
      await createTheses()

      expect(await screen.findByText('Created the folder Theses, but moved only 100 of 228 documents of “Semester theses” to it. Use Move to folder to try again.')).toBeVisible()
      expect(notice()).toHaveClass('sv-recent__notice--error')
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(api.createFolder).toHaveBeenCalledTimes(1)
    })
  })

  it('keeps a single check out of a second new folder when it could not be moved', async () => {
    api.createFolder.mockResolvedValue({ data: { id: 11, name: 'Theses' } })
    api.moveFolderChecks.mockRejectedValue(new Error('Network Error'))
    render(<RecentChecks />)
    fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Move to folder' }))
    fireEvent.click(await within(screen.getByRole('menu', { name: 'Move to folder' })).findByRole('menuitem', { name: 'New folder…' }))
    const dialog = screen.getByRole('dialog', { name: 'New folder' })
    fireEvent.change(within(dialog).getByLabelText('Folder name'), { target: { value: 'Theses' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create and move' }))

    expect(await screen.findByText('Created the folder Theses, but “Fixture paper” could not be moved to it. Use Move to folder to try again.')).toBeVisible()
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.getBatch).not.toHaveBeenCalled()
  })

  it('creates a new folder from the submenu and files the completed batch documents', async () => {
    api.createFolder.mockResolvedValue({ data: { id: 11, name: 'Theses' } })
    api.getBatch.mockResolvedValue({ data: { batch_id: 'b1', checks: [child(21), child(22)] } })
    render(<RecentChecks />)
    const menu = openMenu('Semester theses')
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Move to folder' }))
    fireEvent.click(await within(screen.getByRole('menu', { name: 'Move to folder' })).findByRole('menuitem', { name: 'New folder…' }))
    const dialog = screen.getByRole('dialog', { name: 'New folder' })
    fireEvent.change(within(dialog).getByLabelText('Folder name'), { target: { value: 'Theses' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Create and move' }))
    await waitFor(() => expect(api.moveFolderChecks).toHaveBeenCalledWith(11, [21, 22]))
    expect(api.createFolder).toHaveBeenCalledWith({ name: 'Theses', term: null, note: null })
    expect(await screen.findByText('Moved “Semester theses” to Theses.')).toBeVisible()
  })

  it('deletes a check only after confirmation', async () => {
    render(<RecentChecks />)
    fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Delete check' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete check' })
    expect(within(dialog).getByText('Delete “Fixture paper” from SourceVerifier? An uploaded file or pasted text is deleted too, unless another check uses it. This cannot be undone.')).toBeVisible()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(actions.deleteCheck).not.toHaveBeenCalled()
    fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Delete check' }))
    fireEvent.click(within(screen.getByRole('dialog', { name: 'Delete check' })).getByRole('button', { name: 'Delete check' }))
    await waitFor(() => expect(actions.deleteCheck).toHaveBeenCalledWith(8))
  })

  // Recent checks load at most 50 rows; a batch can have many more documents.
  describe('deleting a batch', () => {
    const members = Array.from({ length: 60 }, (_, index) => child(21 + index))
    const openDelete = () => {
      fireEvent.click(within(openMenu('Semester theses')).getByRole('menuitem', { name: 'Delete check' }))
      return screen.getByRole('dialog', { name: 'Delete check' })
    }
    const submit = dialog => within(dialog).getByRole('button', { name: 'Delete check' })

    it('loads every document of the batch, states their number and deletes them all', async () => {
      let loaded
      api.getBatch.mockReturnValue(new Promise(resolve => { loaded = resolve }))
      render(<RecentChecks />)
      const dialog = openDelete()

      expect(api.getBatch).toHaveBeenCalledWith('b1')
      expect(within(dialog).getByRole('status')).toHaveTextContent('Loading the documents of this batch…')
      expect(submit(dialog)).toBeDisabled()
      await act(async () => loaded({ data: { batch_id: 'b1', total: 60, checks: members } }))
      expect(within(dialog).getByText(/and all 60 documents from SourceVerifier\? An uploaded file or pasted text is deleted too/)).toBeVisible()

      fireEvent.click(submit(dialog))
      await waitFor(() => expect(actions.deleteCheck).toHaveBeenCalledTimes(60))
      expect(actions.deleteCheck.mock.calls.map(call => call[0])).toEqual(members.map(member => member.id))
      expect(await screen.findByText('Deleted “Semester theses”.')).toBeVisible()
    })

    it('reports partial deletion and retries failed children only', async () => {
      api.getBatch.mockResolvedValue({ data: { batch_id: 'b1', checks: [child(21), child(22), child(23)] } })
      actions.deleteCheck.mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('Could not delete')).mockResolvedValueOnce({})
      render(<RecentChecks />)
      const dialog = openDelete()
      await within(dialog).findByText(/and all 3 documents/)
      fireEvent.click(submit(dialog))

      expect(await within(dialog).findByRole('alert')).toHaveTextContent('Could not delete 1 of 3 documents')
      expect(actions.deleteCheck.mock.calls.map(([id]) => id)).toEqual([21, 22, 23])
      expect(within(dialog).getByText(/Delete the remaining 1 document of “Semester theses” from SourceVerifier\? An uploaded file or pasted text is deleted too/)).toBeVisible()
      expect(screen.queryByText('Deleted “Semester theses”.')).toBeNull()
      fireEvent.click(submit(dialog))
      expect(await screen.findByText('Deleted “Semester theses”.')).toBeVisible()
      expect(actions.deleteCheck.mock.calls.map(([id]) => id)).toEqual([21, 22, 23, 22])
    })

    it('cancels documents that still run, also outside the loaded rows', async () => {
      api.getBatch.mockResolvedValue({ data: { batch_id: 'b1', checks: [child(21), child(22), { ...child(23), status: 'in_progress' }] } })
      api.cancelBatch.mockResolvedValue({})
      render(<RecentChecks />)
      const dialog = openDelete()
      await within(dialog).findByText(/and all 3 documents/)
      fireEvent.click(submit(dialog))

      await waitFor(() => expect(actions.deleteCheck).toHaveBeenCalledTimes(3))
      expect(api.cancelBatch).toHaveBeenCalledWith('b1')
    })

    it('does not delete when the documents of the batch could not be loaded', async () => {
      api.getBatch.mockRejectedValue(new Error('Network Error'))
      render(<RecentChecks />)
      const dialog = openDelete()

      expect(await within(dialog).findByRole('alert')).toHaveTextContent('The documents of this batch could not be loaded.')
      expect(submit(dialog)).toBeDisabled()
      fireEvent.submit(dialog.querySelector('form'))
      expect(actions.deleteCheck).not.toHaveBeenCalled()
    })

    // The same batch, asked twice: the first dialog was closed before its answer came.
    it.each(['documents', 'failure'])('fills a reopened dialog only with its own request (earlier %s arrives first)', async earlier => {
      const requests = []
      api.getBatch.mockImplementation(() => new Promise((resolve, reject) => requests.push({ resolve, reject })))
      render(<RecentChecks />)
      fireEvent.click(within(openDelete()).getByRole('button', { name: 'Cancel' }))
      const dialog = openDelete()
      expect(requests).toHaveLength(2)

      await act(async () => (earlier === 'failure' ? requests[0].reject(new Error('Network Error'))
        : requests[0].resolve({ data: { batch_id: 'b1', checks: [child(21), child(22)] } })))
      expect(within(dialog).getByRole('status')).toHaveTextContent('Loading the documents of this batch…')
      expect(within(dialog).queryByRole('alert')).toBeNull()
      expect(submit(dialog)).toBeDisabled()

      await act(async () => requests[1].resolve({ data: { batch_id: 'b1', checks: [child(21), child(22), child(23)] } }))
      expect(within(dialog).getByText(/and all 3 documents/)).toBeVisible()
      expect(within(dialog).queryByRole('alert')).toBeNull()
    })

    it('ignores the documents of a batch whose dialog was closed in the meantime', async () => {
      let loaded
      api.getBatch.mockReturnValue(new Promise(resolve => { loaded = resolve }))
      render(<RecentChecks />)
      fireEvent.click(within(openDelete()).getByRole('button', { name: 'Cancel' }))
      fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Delete check' }))
      await act(async () => loaded({ data: { batch_id: 'b1', checks: members } }))

      const dialog = screen.getByRole('dialog', { name: 'Delete check' })
      expect(dialog).not.toHaveTextContent('documents')
      fireEvent.click(submit(dialog))
      await waitFor(() => expect(actions.deleteCheck).toHaveBeenCalledWith(8))
      expect(actions.deleteCheck).toHaveBeenCalledTimes(1)
    })
  })

  it('starts the check again through the existing recheck endpoint', async () => {
    api.recheck.mockResolvedValue({ data: { session_id: 'new-session', check_id: 30 } })
    render(<RecentChecks />)
    fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Check again' }))
    await waitFor(() => expect(actions.fetchHistory).toHaveBeenCalled())
    expect(api.recheck).toHaveBeenCalledWith(8, {})
    expect(useCheckStore.getState().registerSession).toHaveBeenCalledWith('new-session', 30)
    expect(actions.addToHistory).toHaveBeenCalledWith(expect.objectContaining({ id: 30, status: 'in_progress' }))
  })

  describe('checking again with the settings of the first run', () => {
    const llm = { llm_provider: 'openai', llm_model: 'synthetic-large' }
    const profile = (id, extra = {}) => ({ id, provider: 'openai', model: 'synthetic-large', is_default: false, ...extra })
    const again = (title) => {
      render(<RecentChecks />)
      fireEvent.click(within(openMenu(title)).getByRole('menuitem', { name: 'Check again' }))
    }
    beforeEach(() => {
      useConfigStore.setState({ configs: [profile(5), profile(4, { model: 'other' }), profile(3, { is_default: true })] })
      useKeyStore.setState({ keys: { 'llm:5': 'key-5', 'llm:4': 'key-4', 'llm:3': 'key-3', semantic_scholar: 'key-ss', springer_nature: 'key-sn' } })
      useHistoryStore.setState({ history: [{ ...paper, ...llm }, { ...child(21), ...llm }, { ...child(22), ...llm }] })
    })
    afterEach(() => {
      useConfigStore.setState({ configs: [] })
      useKeyStore.setState({ keys: {} })
    })
    const keys = { llm_config_id: 3, api_key: 'key-3', semantic_scholar_api_key: 'key-ss', springer_nature_api_key: 'key-sn' }

    it('sends the browser keys for the matching profile of a check', async () => {
      api.recheck.mockResolvedValue({ data: { session_id: 'new-session', check_id: 30 } })
      again('Fixture paper')
      await waitFor(() => expect(api.recheck).toHaveBeenCalledWith(8, keys))
    })

    it('sends them for the original profile of a batch, even when it is not the default', async () => {
      useHistoryStore.setState({ history: [{ ...child(21), ...llm, llm_config_id: '5' }] })
      api.recheckBatch.mockResolvedValue({ data: { checks: [{ session_id: 's', check_id: 31 }] } })
      again('Semester theses')
      expect(await screen.findByText('Checking “Semester theses” again.')).toBeVisible()
      expect(api.recheckBatch).toHaveBeenCalledWith('b1', { ...keys, llm_config_id: 5, api_key: 'key-5' })
    })

    it('sends no LLM key for a check that ran without LLM', async () => {
      useHistoryStore.setState({ history: [paper] })
      api.recheck.mockResolvedValue({ data: { session_id: 'new-session', check_id: 30 } })
      again('Fixture paper')
      await waitFor(() => expect(api.recheck).toHaveBeenCalledWith(8, { semantic_scholar_api_key: 'key-ss', springer_nature_api_key: 'key-sn' }))
    })

    it('shows why the check could not start', async () => {
      const detail = 'The LLM profile of this check (openai / synthetic-large) is no longer available. Start a new check with the profile you want to use.'
      api.recheck.mockRejectedValue({ response: { status: 409, data: { detail } } })
      again('Fixture paper')
      expect(await screen.findByText(detail)).toBeVisible()
      expect(actions.addToHistory).not.toHaveBeenCalled()
    })
  })

  it('renames a check with the existing label update', async () => {
    render(<RecentChecks />)
    fireEvent.click(within(openMenu('Fixture paper')).getByRole('menuitem', { name: 'Rename' }))
    const dialog = screen.getByRole('dialog', { name: 'Rename check' })
    fireEvent.change(within(dialog).getByLabelText('Name'), { target: { value: 'Final thesis' } })
    await act(async () => fireEvent.click(within(dialog).getByRole('button', { name: 'Rename' })))
    expect(actions.updateLabel).toHaveBeenCalledWith(8, 'Final thesis')
  })
})
