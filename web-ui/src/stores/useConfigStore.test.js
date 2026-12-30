import { act, renderHook } from '@testing-library/react'
import { describe, it, expect, beforeEach, vi } from 'vitest'

// Mock the api module
vi.mock('../utils/api', () => ({
  getLLMConfigs: vi.fn(() => Promise.resolve({ data: [] })),
  createLLMConfig: vi.fn(() => Promise.resolve({ data: { id: 1 } })),
  updateLLMConfig: vi.fn(() => Promise.resolve({ data: {} })),
  deleteLLMConfig: vi.fn(() => Promise.resolve({ data: {} })),
  setDefaultLLMConfig: vi.fn(() => Promise.resolve({ data: {} })),
}))

describe('useConfigStore', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('should initialize with empty configs', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(result.current.configs).toEqual([])
    expect(result.current.selectedConfigId).toBeNull()
    expect(result.current.selectedExtractionConfigId).toBeNull()
    expect(result.current.isLoading).toBe(false)
  })

  it('restores string environment config selections', async () => {
    localStorage.getItem.mockImplementation((key) => (
      key === 'refchecker_selected_extraction_llm' ? 'env:anthropic' : null
    ))
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    expect(result.current.selectedExtractionConfigId).toBe('env:anthropic')
  })

  it('should have fetchConfigs method', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(typeof result.current.fetchConfigs).toBe('function')
  })

  it('should have addConfig method', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(typeof result.current.addConfig).toBe('function')
  })

  it('should have deleteConfig method', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(typeof result.current.deleteConfig).toBe('function')
  })

  it('should have selectConfig method', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(typeof result.current.selectConfig).toBe('function')
  })

  it('should have getSelectedConfig method', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())
    
    expect(typeof result.current.getSelectedConfig).toBe('function')
  })

  it('should have mode-specific selection methods', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    expect(typeof result.current.selectExtractionConfig).toBe('function')
    expect(typeof result.current.getSelectedExtractionConfig).toBe('function')
  })

  // R34 — Chat-with-PDF and Summarize have independent model selections.
  it('exposes a separate Summarize selection trio mirroring Chat', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    // Initial state slot + chat sibling both present.
    expect(result.current).toHaveProperty('selectedSummaryConfigId')
    expect(result.current.selectedSummaryConfigId).toBeNull()
    expect(typeof result.current.selectSummaryConfig).toBe('function')
    expect(typeof result.current.getSelectedSummaryConfig).toBe('function')
    expect(typeof result.current.selectChatConfig).toBe('function')
    expect(typeof result.current.getSelectedChatConfig).toBe('function')
  })

  it('selectSummaryConfig persists independently of the chat selection (R34)', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    act(() => {
      useConfigStore.setState({
        configs: [
          { id: 1, provider: 'openai', model: 'gpt-4o' },
          { id: 2, provider: 'anthropic', model: 'claude-sonnet-4-6' },
        ],
        selectedChatConfigId: 1,
        selectedSummaryConfigId: 1,
      })
    })

    act(() => { result.current.selectSummaryConfig(2) })

    // Summarize moved to 2; Chat is untouched at 1 — the two routes diverge.
    expect(result.current.selectedSummaryConfigId).toBe(2)
    expect(result.current.selectedChatConfigId).toBe(1)
    expect(result.current.getSelectedSummaryConfig().id).toBe(2)
    expect(result.current.getSelectedChatConfig().id).toBe(1)
    expect(localStorage.setItem).toHaveBeenCalledWith('refchecker_selected_summary_llm', '2')
  })

  it('getSelectedSummaryConfig falls back to the chat selection when unset (R34)', async () => {
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    act(() => {
      useConfigStore.setState({
        configs: [
          { id: 1, provider: 'openai', model: 'gpt-4o' },
          { id: 2, provider: 'anthropic', model: 'claude-sonnet-4-6' },
        ],
        selectedChatConfigId: 2,
        selectedExtractionConfigId: 1,
        selectedSummaryConfigId: null,
      })
    })

    // No summary-specific pick → falls back to chat (2), not extraction (1).
    expect(result.current.getSelectedSummaryConfig().id).toBe(2)
  })

  it('deleteConfig resets the summary selection like the chat selection', async () => {
    const api = await import('../utils/api')
    api.deleteLLMConfig.mockResolvedValueOnce({ data: {} })
    const { useConfigStore } = await import('./useConfigStore')
    const { result } = renderHook(() => useConfigStore())

    act(() => {
      useConfigStore.setState({
        configs: [
          { id: 1, provider: 'openai', model: 'gpt-4o' },
          { id: 2, provider: 'anthropic', model: 'claude-sonnet-4-6' },
        ],
        selectedExtractionConfigId: 1,
        selectedChatConfigId: 2,
        selectedSummaryConfigId: 2,
      })
    })

    await act(async () => { await result.current.deleteConfig(2) })

    expect(result.current.selectedSummaryConfigId).toBeNull()
    expect(result.current.selectedChatConfigId).toBeNull()
    expect(result.current.getSelectedSummaryConfig().id).toBe(1)
    expect(result.current.getSelectedChatConfig().id).toBe(1)
  })

  describe('choices for Chat and Summarize', () => {
    const CHAT = 'refchecker_selected_chat_llm'
    const SUMMARY = 'refchecker_selected_summary_llm'

    async function load(stored = {}) {
      localStorage.getItem.mockImplementation(key => stored[key] ?? null)
      const api = await import('../utils/api')
      api.getLLMConfigs.mockResolvedValue({ data: [1, 2, 3].map(id => ({ id, provider: 'vllm', model: `model-${id}`, is_default: id === 1 })) })
      const { useConfigStore } = await import('./useConfigStore')
      await act(async () => { await useConfigStore.getState().fetchConfigs() })
      localStorage.getItem.mockReset()
      return useConfigStore
    }
    const used = store => [store.getState().getSelectedChatConfig().id, store.getState().getSelectedSummaryConfig().id]

    it('stores nothing until the user chooses, so Summarize follows Chat', async () => {
      const store = await load()
      expect(used(store)).toEqual([1, 1])
      for (const key of [CHAT, SUMMARY]) expect(localStorage.setItem).not.toHaveBeenCalledWith(key, expect.anything())
      act(() => { store.getState().selectChatConfig(2) })
      expect(used(store)).toEqual([2, 2])
      expect(localStorage.setItem).not.toHaveBeenCalledWith(SUMMARY, expect.anything())
    })

    it('keeps stored choices, also those that an older version stored on its own', async () => {
      const store = await load({ [CHAT]: '2', [SUMMARY]: '1' })
      expect(used(store)).toEqual([2, 1])
      expect(localStorage.removeItem).not.toHaveBeenCalled()
    })

    it('follows again when the stored entry no longer exists', async () => {
      const store = await load({ [CHAT]: '2', [SUMMARY]: '9' })
      expect(used(store)).toEqual([2, 2])
    })
  })

  it('puts a new entry where it is after a reload: first', async () => {
    const api = await import('../utils/api')
    api.createLLMConfig.mockResolvedValueOnce({ data: { id: 7, provider: 'vllm' } })
    const { useConfigStore } = await import('./useConfigStore')
    useConfigStore.setState({ configs: [{ id: 5, provider: 'vllm' }, { id: 'env:openai', provider: 'openai' }] })
    await act(async () => { await useConfigStore.getState().addConfig({ name: 'new' }, { selectFor: 'chat' }) })
    expect(useConfigStore.getState().configs.map(({ id }) => id)).toEqual([7, 5, 'env:openai'])
  })

  describe('model for the reference texts', () => {
    const KEY = 'refchecker_selected_references_llm'
    const configs = [1, 2, 3].map(id => ({ id, provider: 'vllm', model: `model-${id}`, is_default: id === 1 }))

    async function load() {
      const api = await import('../utils/api')
      api.getLLMConfigs.mockResolvedValue({ data: configs })
      const { useConfigStore } = await import('./useConfigStore')
      await act(async () => { await useConfigStore.getState().fetchConfigs() })
      return useConfigStore
    }

    it('has its own selection that survives a reload', async () => {
      const store = await load()
      act(() => { store.getState().selectReferencesConfig(3) })
      expect(store.getState().getSelectedReferencesConfig().id).toBe(3)
      expect(store.getState().getSelectedChatConfig().id).toBe(1)
      expect(store.getState().getSelectedSummaryConfig().id).toBe(1)
      expect(store.getState().getSelectedExtractionConfig().id).toBe(1)
      expect(localStorage.setItem).toHaveBeenCalledWith(KEY, '3')
    })

    it('follows the chat model until one is chosen', async () => {
      const store = await load()
      expect(store.getState().selectedReferencesConfigId).toBeNull()
      act(() => { store.getState().selectChatConfig(2) })
      expect(store.getState().getSelectedReferencesConfig().id).toBe(2)
      expect(localStorage.setItem).not.toHaveBeenCalledWith(KEY, expect.anything())
    })

    it('restores a stored choice and forgets one that no longer exists', async () => {
      localStorage.getItem.mockImplementation(key => (key === KEY ? '3' : null))
      expect((await load()).getState().getSelectedReferencesConfig().id).toBe(3)
      vi.resetModules()
      localStorage.getItem.mockImplementation(key => (key === KEY ? '9' : null))
      const store = await load()
      expect(store.getState().selectedReferencesConfigId).toBeNull()
      expect(store.getState().getSelectedReferencesConfig().id).toBe(1)
      localStorage.getItem.mockReset()
    })

    it('falls back again when the chosen configuration is deleted', async () => {
      const store = await load()
      act(() => { store.getState().selectReferencesConfig(3) })
      await act(async () => { await store.getState().deleteConfig(3) })
      expect(store.getState().selectedReferencesConfigId).toBeNull()
      expect(store.getState().getSelectedReferencesConfig().id).toBe(1)
      expect(localStorage.removeItem).toHaveBeenCalledWith(KEY)
    })
  })

})
