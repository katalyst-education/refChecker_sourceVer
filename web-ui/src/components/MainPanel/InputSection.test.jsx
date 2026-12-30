import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import InputSection from './InputSection'
import GlobalDropZone from './GlobalDropZone'
import { useRefusedReferenceFiles } from '../../stores/useRefusedReferenceFiles'
import { zipFile } from '../../test/zipFile'


const mocks = vi.hoisted(() => ({
  startBatchCheck: vi.fn(),
  startBatchFileCheck: vi.fn(),
  startCheckApi: vi.fn(),
  startCheck: vi.fn(),
  cancelCheckStore: vi.fn(),
  reset: vi.fn(),
  setError: vi.fn(),
  fetchHistory: vi.fn(),
  clearSelection: vi.fn(),
  selectCheck: vi.fn(),
  addToHistory: vi.fn(),
  registerSession: vi.fn(),
  getSelectedConfig: vi.fn(),
  getSelectedExtractionConfig: vi.fn(),
  getKey: vi.fn(),
  logger: {
    info: vi.fn(),
    warn: vi.fn(),
    error: vi.fn(),
    debug: vi.fn(),
  },
}))

vi.mock('../../utils/api', () => ({
  startBatchCheck: mocks.startBatchCheck,
  startBatchFileCheck: mocks.startBatchFileCheck,
  startCheck: mocks.startCheckApi,
  cancelCheck: vi.fn(),
  getFolders: vi.fn(() => Promise.resolve({ data: [{ id: 3, name: 'Seminar', check_count: 0 }] })),
}))

vi.mock('../../utils/logger', () => ({
  logger: mocks.logger,
}))

vi.mock('../../stores/useCheckStore', () => {
  const useCheckStore = () => ({
    status: 'idle',
    startCheck: mocks.startCheck,
    reset: mocks.reset,
    cancelCheck: mocks.cancelCheckStore,
    setError: mocks.setError,
  })

  useCheckStore.getState = () => ({
    registerSession: mocks.registerSession,
    sessionId: null,
  })

  return { useCheckStore }
})

vi.mock('../../stores/useConfigStore', () => ({
  useConfigStore: () => ({
    getSelectedConfig: mocks.getSelectedConfig,
    getSelectedExtractionConfig: mocks.getSelectedExtractionConfig,
  }),
}))

vi.mock('../../stores/useHistoryStore', () => {
  const useHistoryStore = () => ({
    fetchHistory: mocks.fetchHistory,
    clearSelection: mocks.clearSelection,
    selectCheck: mocks.selectCheck,
  })

  useHistoryStore.getState = () => ({
    addToHistory: mocks.addToHistory,
    selectedCheckId: -1,
  })

  return { useHistoryStore }
})

vi.mock('../../stores/useKeyStore', () => {
  const useKeyStore = () => ({})

  useKeyStore.getState = () => ({
    getKey: mocks.getKey,
  })

  return { useKeyStore }
})

describe('InputSection bulk mode', () => {
  beforeEach(() => {
    vi.clearAllMocks()

    mocks.getSelectedConfig.mockReturnValue({
      id: 7,
      provider: 'anthropic',
      model: 'claude-4',
      name: 'Hosted Claude',
    })
    mocks.getSelectedExtractionConfig.mockReturnValue({
      id: 7,
      provider: 'anthropic',
      model: 'claude-4',
      name: 'Hosted Claude',
    })
    mocks.getKey.mockImplementation((provider) => {
      if (provider === 'anthropic') return 'llm-key'
      if (provider === 'semantic_scholar') return 'ss-key'
      if (provider === 'paperclip') return 'paperclip-key'
      return null
    })
    mocks.startBatchCheck.mockResolvedValue({
      data: {
        batch_id: 'batch-1',
        batch_label: '2401.12345',
        checks: [
          {
            session_id: 'session-1',
            check_id: 42,
            source: '2401.12345',
          },
        ],
      },
    })
  })

  it.each([true, false])('sets a multipart destination only for a targeted single file (%s)', async (targeted) => {
    const file = new File(['paper'], 'paper.txt', { type: 'text/plain' })
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 'session', check_id: 42 } })
    const onStarted = vi.fn()
    const { container } = render(<InputSection uploadFolder={targeted ? { id: 8, name: 'Course' } : null} onFolderUploadStarted={onStarted} />)
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [file] } })
    if (targeted) {
      expect(screen.getByText('Course', { selector: 'strong' })).toBeVisible()
      expect(screen.queryByRole('tab', { name: 'Paste text' })).not.toBeInTheDocument()
      expect(screen.getByLabelText('Add to folder')).toBeDisabled()
    }
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    await waitFor(() => expect(mocks.startCheck).toHaveBeenCalled())
    expect(onStarted.mock.calls).toEqual(targeted ? [[8]] : [])
    const submitted = mocks.startCheckApi.mock.calls[0][0]
    expect(submitted.get('target_folder_id')).toBe(targeted ? '8' : null)
    expect(submitted.get('file').name).toBe('paper.txt')
  })

  it.each(['window drop', 'desktop file event', 'local drop', 'file picker'])('only submits after explicit confirmation: %s', async (source) => {
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 'session', check_id: 42 } })
    const { container } = render(<><GlobalDropZone /><InputSection /></>)
    const file = new File(['paper'], 'paper.txt', { type: 'text/plain' })
    const files = [file]
    if (source === 'window drop') {
      fireEvent.click(screen.getByRole('tab', { name: 'Paste text' }))
      fireEvent.drop(document.body, { dataTransfer: { files } })
    } else if (source === 'desktop file event') {
      fireEvent(window, new CustomEvent('refchecker:open-file', { detail: { file } }))
    } else if (source === 'local drop') {
      fireEvent.drop(screen.getByText('Drag files here'), { dataTransfer: { files } })
    } else {
      fireEvent.change(container.querySelector('input[type="file"]'), { target: { files } })
    }

    expect(mocks.startCheckApi).not.toHaveBeenCalled()
    expect(screen.getByText(file.name)).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    await waitFor(() => expect(mocks.startCheck).toHaveBeenCalledTimes(1))
    expect(mocks.startCheckApi).toHaveBeenCalledTimes(1)
    expect(mocks.startCheckApi.mock.calls[0][0].get('file').name).toBe(file.name)
  })

  it('leaves empty files out of a bulk upload and says so', async () => {
    mocks.startBatchFileCheck.mockResolvedValue({ data: { batch_id: 'batch', batch_label: 'Batch', checks: [
      { session_id: 'session-1', check_id: 42, source: 'first.txt' },
    ] } })
    const { container } = render(<InputSection uploadFolder={{ id: 8, name: 'Course' }} />)
    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    const files = [new File(['paper'], 'first.txt'), new File([], 'empty.txt')]
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files } })

    expect(screen.getByText('1 file ready')).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('Skipped 1 empty file: empty.txt')
    fireEvent.click(screen.getByRole('button', { name: 'Check 1 file' }))
    await waitFor(() => expect(mocks.startBatchFileCheck).toHaveBeenCalled())
    expect(mocks.startBatchFileCheck.mock.calls[0][0].getAll('files').map((file) => file.name)).toEqual(['first.txt'])
  })

  it('uses the existing batch file path with a folder destination', async () => {
    mocks.startBatchFileCheck.mockResolvedValue({ data: { batch_id: 'batch', batch_label: 'Batch', checks: [
      { session_id: 'session-1', check_id: 42, source: 'first.txt' },
      { session_id: 'session-2', check_id: 43, source: 'second.txt' },
    ] } })
    const onStarted = vi.fn()
    const { container } = render(<InputSection uploadFolder={{ id: 8, name: 'Course' }} onFolderUploadStarted={onStarted} />)
    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    expect(screen.queryByRole('button', { name: /URLs or arXiv IDs instead/ })).not.toBeInTheDocument()
    const files = [new File(['paper'], 'first.txt'), new File(['paper'], 'second.txt')]
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files } })
    expect(screen.getByText('2 files ready')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Check 2 files' }))
    await waitFor(() => expect(onStarted).toHaveBeenCalledWith(8))
    const submitted = mocks.startBatchFileCheck.mock.calls[0][0]
    expect(submitted.get('target_folder_id')).toBe('8')
    expect(submitted.getAll('files').map((file) => file.name)).toEqual(['first.txt', 'second.txt'])
  })

  it('flags bulk lines that are neither URLs nor arXiv IDs and does not start them', () => {
    render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }))
    const textarea = screen.getByPlaceholderText(/Enter one URL or ArXiv ID per line/i)
    fireEvent.change(textarea, { target: { value: 'not a url\n2401.12345\nhttp://' } })

    const hints = screen.getByRole('list', { name: 'Lines that cannot be checked' })
    expect(hints).toHaveTextContent('Line 1: “not a url” – Not a URL (http:// or https://) or an arXiv ID')
    expect(hints).toHaveTextContent('Line 3: “http://” – The URL has no valid host name')
    expect(textarea).toHaveAttribute('aria-invalid', 'true')
    expect(textarea).toHaveAttribute('aria-describedby', hints.id)
    expect(screen.getByText('1 paper to check')).toBeVisible()
    const submit = screen.getByRole('button', { name: 'Check 1 paper' })
    expect(submit).toBeDisabled()
    fireEvent.click(submit)
    expect(mocks.startBatchCheck).not.toHaveBeenCalled()

    fireEvent.change(textarea, { target: { value: '2401.12345\nhttps://example.org/paper' } })
    expect(screen.queryByRole('list', { name: 'Lines that cannot be checked' })).toBeNull()
    expect(textarea).not.toHaveAttribute('aria-invalid')
    expect(screen.getByRole('button', { name: 'Check 2 papers' })).toBeEnabled()
  })

  it('lists the lines the server refused with 422 by their line number', async () => {
    mocks.startBatchCheck.mockRejectedValueOnce({ response: { status: 422, data: { detail: {
      message: 'Some entries are not URLs or arXiv IDs',
      invalid: [{ index: 1, value: 'http://169.254.169.254/', reason: 'Refusing to fetch non-public address: 169.254.169.254' }],
    } } } })
    render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }))
    fireEvent.change(screen.getByPlaceholderText(/Enter one URL or ArXiv ID per line/i), {
      target: { value: '2401.12345\n\nhttp://169.254.169.254/' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Check 2 papers' }))

    const refused = await screen.findByRole('list', { name: 'Lines the server refused' })
    expect(refused).toHaveTextContent('Line 3: “http://169.254.169.254/” – Refusing to fetch non-public address: 169.254.169.254')
    expect(within(refused).getAllByRole('listitem')).toHaveLength(1)
  })

  it.each([
    [403, 'Request from another website refused.'],
    [409, 'The LLM profile has its own endpoint and needs its own API key.'],
  ])('shows why the server refused the start with %i instead of blaming the input', async (status, detail) => {
    mocks.startBatchCheck.mockRejectedValueOnce({ response: { status, data: { detail } } })
    render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }))
    fireEvent.change(screen.getByPlaceholderText(/Enter one URL or ArXiv ID per line/i), { target: { value: '2401.12345' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check 1 paper' }))

    expect(await screen.findByText(new RegExp(detail))).toBeVisible()
    expect(screen.queryByText(/Check your input/)).toBeNull()
  })

  it('forwards browser-stored keys when starting a bulk URL batch', async () => {
    render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    // The URL list is kept, one link away from the file drop zone.
    fireEvent.click(screen.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }))
    fireEvent.change(screen.getByPlaceholderText(/Enter one URL or ArXiv ID per line/i), {
      target: { value: '2401.12345' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Check 1 paper' }))

    await waitFor(() => {
      expect(mocks.startBatchCheck).toHaveBeenCalledWith({
        urls: ['2401.12345'],
        batch_label: '2401.12345',
        llm_config_id: 7,
        llm_provider: 'anthropic',
        llm_model: 'claude-4',
        use_llm: true,
        api_key: 'llm-key',
        semantic_scholar_api_key: 'ss-key',
        paperclip_api_key: 'paperclip-key',
      })
    })

    expect(mocks.clearSelection).not.toHaveBeenCalled()
    expect(mocks.registerSession).toHaveBeenCalledWith('session-1', 42)
    expect(mocks.addToHistory).toHaveBeenCalledWith(expect.objectContaining({
      id: 42,
      paper_source: '2401.12345',
      llm_provider: 'anthropic',
      llm_model: 'claude-4',
      llm_config_id: 7,
      batch_id: 'batch-1',
      batch_label: '2401.12345',
    }))
    expect(mocks.selectCheck).toHaveBeenCalledWith(42)
    expect(mocks.startCheck).toHaveBeenCalledWith('session-1', 42, '2401.12345', 'url', null)
  })
})

describe('InputSection contained tabs', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getSelectedConfig.mockReturnValue(null)
    mocks.getSelectedExtractionConfig.mockReturnValue({ id: 2, provider: 'vllm', model: 'ds41' })
    mocks.getKey.mockReturnValue(null)
  })

  it('starts on Upload file with the three design tabs and the extraction model', () => {
    render(<InputSection />)

    const tabs = screen.getAllByRole('tab')
    expect(tabs.map(tab => tab.textContent)).toEqual(['Upload file', 'Paste text', 'Bulk'])
    expect(screen.getByRole('tab', { name: 'Upload file' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tabpanel')).toHaveAccessibleName('Upload file')
    expect(screen.getByText('Drag files here')).toBeVisible()
    expect(screen.getByText('Extraction model: vllm / ds41')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Check references' })).toBeDisabled()
    expect(screen.queryByRole('tab', { name: 'URL / ArXiv ID' })).toBeNull()
  })

  it('moves between tabs with the arrow keys (roving tabindex)', () => {
    render(<InputSection />)

    const upload = screen.getByRole('tab', { name: 'Upload file' })
    upload.focus()
    fireEvent.keyDown(upload, { key: 'ArrowRight' })
    const paste = screen.getByRole('tab', { name: 'Paste text' })
    expect(paste).toHaveAttribute('aria-selected', 'true')
    expect(paste).toHaveFocus()
    expect(upload).toHaveAttribute('tabindex', '-1')
    fireEvent.keyDown(paste, { key: 'ArrowLeft' })
    fireEvent.keyDown(upload, { key: 'End' })
    expect(screen.getByRole('tab', { name: 'Bulk' })).toHaveAttribute('aria-selected', 'true')
  })

  it('counts pasted words, clears the text and submits pasted text', async () => {
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 's', check_id: 5 } })
    render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Paste text' }))
    const textarea = screen.getByRole('textbox', { name: 'Pasted text' })
    fireEvent.change(textarea, { target: { value: 'Smith, J. (2020). A study. Journal.' } })
    expect(screen.getByText('About 6 words pasted')).toBeVisible()
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))
    expect(textarea).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Check references' })).toBeDisabled()
    fireEvent.change(textarea, { target: { value: 'Smith 2020' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    await waitFor(() => expect(mocks.startCheckApi).toHaveBeenCalled())
    expect(mocks.startCheckApi.mock.calls[0][0].get('source_text')).toBe('Smith 2020')
  })

  it('sends an optional bulk folder chosen in the Add to folder select', async () => {
    mocks.startBatchFileCheck.mockResolvedValue({ data: { batch_id: 'b', batch_label: 'Batch', checks: [
      { session_id: 'session-1', check_id: 42, source: 'a.pdf' },
      { session_id: 'session-2', check_id: 43, source: 'b.pdf' },
    ] } })
    const { container } = render(<InputSection />)

    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    const files = ['a', 'b', 'c', 'd'].map(name => new File(['paper'], name + '.pdf'))
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files } })
    expect(screen.getAllByRole('listitem')).toHaveLength(3)
    fireEvent.click(screen.getByRole('button', { name: 'Show all 4 files' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove d.pdf' }))
    expect(screen.getByText('3 files ready')).toBeVisible()
    const select = screen.getByLabelText('Add to folder')
    await screen.findByRole('option', { name: 'Seminar' })
    fireEvent.change(select, { target: { value: '3' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check 3 files' }))
    await waitFor(() => expect(mocks.startBatchFileCheck).toHaveBeenCalled())
    expect(mocks.startBatchFileCheck.mock.calls[0][0].get('target_folder_id')).toBe('3')
  })
})

describe('InputSection missing LLM key warning', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getKey.mockReturnValue(null)
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 'session', check_id: 42 } })
  })

  it.each([
    ['vllm', false],
    ['lmstudio', false],
    ['anthropic', true],
  ])('warns about a missing key only when %s needs one', async (provider, warns) => {
    mocks.getSelectedConfig.mockReturnValue(null)
    mocks.getSelectedExtractionConfig.mockReturnValue({ id: 2, provider, model: 'synthetic', has_key: false })
    const { container } = render(<InputSection />)
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files: [new File(['paper'], 'paper.txt', { type: 'text/plain' })] } })
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    await waitFor(() => expect(mocks.startCheckApi).toHaveBeenCalled())

    const keyWarnings = mocks.logger.warn.mock.calls.filter(([, message]) => /No API key/.test(message))
    expect(keyWarnings).toHaveLength(warns ? 1 : 0)
  })
})

describe('InputSection reference files', () => {
  const REFUSED = [{ name: 'fake.pdf', archive: 'sources.zip', reason: 'The file is not a valid PDF file.' }]
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getKey.mockReturnValue(null)
    useRefusedReferenceFiles.setState({ byCheck: {} })
    Object.assign(HTMLDialogElement.prototype, {
      showModal() { this.setAttribute('open', '') },
      close() { this.removeAttribute('open') },
    })
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 'session', check_id: 42, attachments: { added: 2, rejected: REFUSED } } })
  })

  const attach = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Attach files' }))
    const dialog = screen.getByRole('dialog', { name: 'Reference files' })
    // The whole dialog takes the drop. Neither the page nor the window may use it as the document to check.
    fireEvent.drop(dialog, { dataTransfer: { files: [new File(['x'], 'source.pdf'), zipFile('sources.zip', { 'a.pdf': 'a', 'b.txt': 'b', 'c.docx': 'c' })] } })
    await within(dialog).findByText('source.pdf')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Remove a.pdf' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Done' }))
  }

  it('starts one check with the document and its reference files, never a batch', async () => {
    const { container } = render(<><GlobalDropZone /><InputSection /></>)
    await attach()
    expect(screen.getByRole('button', { name: 'Check references' })).toBeDisabled()
    expect(screen.getByText('Drag files here')).toBeInTheDocument()
    fireEvent.change(container.querySelector('.sv-dropzone input[type="file"]'), { target: { files: [new File(['paper'], 'paper.docx')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    await waitFor(() => expect(mocks.startCheck).toHaveBeenCalled())
    const [submitted] = mocks.startCheckApi.mock.calls[0]
    expect(submitted.get('file').name).toBe('paper.docx')
    expect(submitted.getAll('reference_files').map(file => file.name)).toEqual(['source.pdf', 'sources.zip'])
    expect(JSON.parse(submitted.get('reference_skip'))).toEqual({ 1: [0, 1] })
    expect(mocks.startBatchFileCheck).not.toHaveBeenCalled()
    expect(useRefusedReferenceFiles.getState().byCheck).toEqual({ 42: REFUSED })
    expect(screen.getByText('Reference files (optional)')).toBeInTheDocument()
  })

  it('keeps the files for pasted text and after a refused start, but does not offer them for a batch', async () => {
    mocks.startCheckApi.mockRejectedValue({ response: { status: 429 } })
    render(<InputSection />)
    await attach()
    fireEvent.click(screen.getByRole('tab', { name: 'Paste text' }))
    fireEvent.change(screen.getByLabelText('Pasted text'), { target: { value: '[1] A synthetic reference.' } })
    fireEvent.click(screen.getByRole('button', { name: 'Check references' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Too many checks are running')
    expect(mocks.startCheckApi.mock.calls[0][0].getAll('reference_files')).toHaveLength(2)
    expect(screen.getByText(/^2 reference files/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('tab', { name: 'Bulk' }))
    expect(screen.queryByRole('region', { name: 'Reference files' })).not.toBeInTheDocument()
  })
})
