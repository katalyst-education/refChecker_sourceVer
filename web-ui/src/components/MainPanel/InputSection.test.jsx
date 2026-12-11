import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import InputSection from './InputSection'

vi.mock('../DatabaseAvailability/DatabaseAvailability', () => ({ DatabaseAvailabilityPanel: () => <div>Database availability</div> }))

const mocks = vi.hoisted(() => ({
  startBatchCheck: vi.fn(),
  startBatchFileCheck: vi.fn(),
  startCheckApi: vi.fn(),
  selectedFile: null,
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

vi.mock('../../hooks/useFileUpload', () => ({
  useFileUpload: () => ({
    file: mocks.selectedFile,
    isDragging: false,
    error: null,
    handleDragEnter: vi.fn(),
    handleDragLeave: vi.fn(),
    handleDragOver: vi.fn(),
    handleDrop: vi.fn(),
    handleInputChange: vi.fn(),
    clearFile: vi.fn(),
  }),
}))

describe('InputSection bulk mode', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.selectedFile = null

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
    mocks.selectedFile = new File(['paper'], 'paper.txt', { type: 'text/plain' })
    mocks.startCheckApi.mockResolvedValue({ data: { session_id: 'session', check_id: 42 } })
    const onStarted = vi.fn()
    render(<InputSection uploadFolder={targeted ? { id: 8, name: 'Course' } : null} onFolderUploadStarted={onStarted} />)
    if (targeted) {
      expect(screen.getByText('Course')).toBeVisible()
      expect(screen.queryByRole('button', { name: 'Paste Text' })).not.toBeInTheDocument()
    }
    fireEvent.click(screen.getByRole('button', { name: 'Check References' }))
    await waitFor(() => expect(mocks.startCheck).toHaveBeenCalled())
    expect(onStarted.mock.calls).toEqual(targeted ? [[8]] : [])
    const submitted = mocks.startCheckApi.mock.calls[0][0]
    expect(submitted.get('target_folder_id')).toBe(targeted ? '8' : null)
    expect(submitted.get('file').name).toBe('paper.txt')
  })

  it('uses the existing batch file path with a folder destination', async () => {
    mocks.startBatchFileCheck.mockResolvedValue({ data: { batch_id: 'batch', batch_label: 'Batch', checks: [] } })
    const onStarted = vi.fn()
    const { container } = render(<InputSection uploadFolder={{ id: 8, name: 'Course' }} onFolderUploadStarted={onStarted} />)
    fireEvent.click(screen.getByRole('button', { name: 'Bulk' }))
    expect(screen.queryByRole('button', { name: 'List of URLs' })).not.toBeInTheDocument()
    const files = [new File(['paper'], 'first.txt'), new File(['paper'], 'second.txt')]
    fireEvent.change(container.querySelector('input[type="file"]'), { target: { files } })
    fireEvent.click(screen.getByRole('button', { name: 'Check 2 Files' }))
    await waitFor(() => expect(onStarted).toHaveBeenCalledWith(8))
    const submitted = mocks.startBatchFileCheck.mock.calls[0][0]
    expect(submitted.get('target_folder_id')).toBe('8')
    expect(submitted.getAll('files').map((file) => file.name)).toEqual(['first.txt', 'second.txt'])
  })

  it('forwards browser-stored keys when starting a bulk URL batch', async () => {
    render(<InputSection />)

    fireEvent.click(screen.getByRole('button', { name: 'Bulk' }))
    fireEvent.change(screen.getByPlaceholderText(/Enter one URL or ArXiv ID per line/i), {
      target: { value: '2401.12345' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Check 1 Paper' }))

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

    expect(mocks.clearSelection).toHaveBeenCalledTimes(1)
    expect(mocks.registerSession).toHaveBeenCalledWith('session-1', 42)
    expect(mocks.addToHistory).toHaveBeenCalledWith(expect.objectContaining({
      id: 42,
      paper_source: '2401.12345',
      llm_provider: 'anthropic',
      llm_model: 'claude-4',
      batch_id: 'batch-1',
      batch_label: '2401.12345',
    }))
    expect(mocks.selectCheck).toHaveBeenCalledWith(42)
    expect(mocks.startCheck).toHaveBeenCalledWith('session-1', 42, '2401.12345', 'url', null)
  })
})

describe('InputSection mode tabs — hover state', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getSelectedConfig.mockReturnValue(null)
    mocks.getSelectedExtractionConfig.mockReturnValue(null)
    mocks.getKey.mockReturnValue(null)
  })

  // Regression: hover used to be applied by mutating the DOM style directly and
  // reset only when the tab was NOT selected. Clicking a hovered tab therefore
  // left the grey hover fill stranded on it forever.
  it('does not leave a stale hover background on a tab after it is selected then deselected', () => {
    render(<InputSection />)

    const textTab = screen.getByRole('button', { name: 'Paste Text' })
    const fileTab = screen.getByRole('button', { name: 'Upload File' })

    fireEvent.mouseEnter(textTab)
    expect(textTab.style.backgroundColor).toBe('var(--color-bg-hover)')

    // Select it while hovered, then move the pointer away.
    fireEvent.click(textTab)
    fireEvent.mouseLeave(textTab)
    expect(textTab.style.backgroundColor).toBe('var(--color-bg-primary)')

    // Switching back must not leave the previously-hovered tab greyed out.
    fireEvent.click(fileTab)
    expect(textTab.style.backgroundColor).toBe('var(--color-bg-primary)')
    expect(textTab.style.border).toBe('1px solid var(--color-border)')
  })

  it('offers no single URL / ArXiv ID tab and starts on file upload', () => {
    render(<InputSection />)

    expect(screen.queryByRole('button', { name: 'URL / ArXiv ID' })).toBeNull()
    expect(screen.queryByPlaceholderText(/Enter ArXiv ID/i)).toBeNull()
    expect(screen.getByRole('button', { name: 'Upload File' }).style.border).toBe('1px solid var(--color-accent)')
  })

  it('keeps the active tab unhighlighted by hover and restores hover on re-enter', () => {
    render(<InputSection />)

    const fileTab = screen.getByRole('button', { name: 'Upload File' })
    const textTab = screen.getByRole('button', { name: 'Paste Text' })

    // Active tab never takes the hover fill.
    fireEvent.mouseEnter(fileTab)
    expect(fileTab.style.backgroundColor).toBe('var(--color-bg-primary)')
    fireEvent.mouseLeave(fileTab)

    fireEvent.mouseEnter(textTab)
    expect(textTab.style.backgroundColor).toBe('var(--color-bg-hover)')
    fireEvent.mouseLeave(textTab)
    expect(textTab.style.backgroundColor).toBe('var(--color-bg-primary)')
  })
})
