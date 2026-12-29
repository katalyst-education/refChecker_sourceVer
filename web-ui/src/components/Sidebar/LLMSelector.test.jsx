import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { act } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../../utils/logger', () => ({
  logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() },
}))

// LLMConfigModal pulls in api/validation machinery that isn't relevant here;
// stub it out so the selector can be tested in isolation.
vi.mock('./LLMConfigModal', () => ({
  default: ({ isOpen, prefillConfig }) => (isOpen ? <output>{prefillConfig ? 'fills in an entry' : 'adds an entry'}</output> : null),
}))

import { useConfigStore } from '../../stores/useConfigStore'
import { useAuthStore } from '../../stores/useAuthStore'
import { useKeyStore } from '../../stores/useKeyStore'
import LLMSelector from './LLMSelector'

describe('LLMSelector', () => {
  beforeEach(() => {
    localStorage.clear()
    useKeyStore.setState({ keys: {} })
    useAuthStore.setState({ multiuser: true })
    useConfigStore.setState({
      configs: [{ id: 42, provider: 'anthropic', model: 'claude-sonnet-4-6', has_key: false }],
      selectedConfigId: null,
      selectedExtractionConfigId: 42,
      selectedChatConfigId: null,
      selectedSummaryConfigId: null,
      selectedReferencesConfigId: null,
      isLoading: false,
    })
  })

  it('re-renders and shows the config as configured as soon as a browser key is set (regression test)', () => {
    render(<LLMSelector mode="extraction" />)

    // No key yet — selector should show the placeholder.
    expect(screen.getByText('No LLM configured')).toBeTruthy()

    // Simulate LLMConfigModal saving a key for this config in another part of the tree.
    act(() => {
      useKeyStore.getState().setKey('llm:42', 'sk-test-key-123')
    })

    // The selector must react to the key-store update without needing an
    // unrelated re-render to pick up the change.
    expect(screen.queryByText('No LLM configured')).toBeNull()
    expect(screen.getByText('claude-sonnet-4-6')).toBeTruthy()
  })

  it.each([['extraction', 'fills in an entry'], ['chat', 'adds an entry'], ['summarize', 'adds an entry'], ['references', 'adds an entry']])(
    'does not change the entry of another task when a model is added (%s)', (mode, expected) => {
      render(<LLMSelector mode={mode} />)
      fireEvent.click(screen.getByRole('button', { name: 'No LLM configured' }))
      fireEvent.click(screen.getByRole('button', { name: 'Add LLM Configuration' }))
      expect(screen.getByText(expected)).toBeTruthy()
    })

  it('chooses the model for the reference texts without changing the other tasks', () => {
    useAuthStore.setState({ multiuser: false })
    useConfigStore.setState({
      configs: [{ id: 1, provider: 'vllm', model: 'model-one' }, { id: 2, provider: 'vllm', model: 'model-two' }],
      selectedConfigId: 1, selectedExtractionConfigId: 1, selectedChatConfigId: 1, selectedSummaryConfigId: 1,
    })
    render(<LLMSelector mode="references" />)
    fireEvent.click(screen.getByRole('button', { name: 'model-one' }))
    expect(screen.getByText('vllm / model-two / local')).toBeTruthy()
    fireEvent.click(screen.getByText('model-two'))

    expect(screen.getByRole('button', { name: 'model-two' })).toBeTruthy()
    const state = useConfigStore.getState()
    expect(state.selectedReferencesConfigId).toBe(2)
    expect([state.selectedConfigId, state.selectedExtractionConfigId, state.selectedChatConfigId, state.selectedSummaryConfigId]).toEqual([1, 1, 1, 1])
  })

  describe('with the keyboard', () => {
    const onDocumentKey = vi.fn()

    beforeEach(() => {
      onDocumentKey.mockClear()
      document.addEventListener('keydown', onDocumentKey)
      useAuthStore.setState({ multiuser: false })
      useConfigStore.setState({
        configs: [{ id: 1, provider: 'vllm', model: 'model-one' }, { id: 2, provider: 'vllm', model: 'model-two' }],
        selectedConfigId: 1, selectedExtractionConfigId: 1, selectedChatConfigId: 2,
        deleteConfig: async id => useConfigStore.setState(state => ({ configs: state.configs.filter(config => config.id !== id) })),
      })
    })
    afterEach(() => document.removeEventListener('keydown', onDocumentKey))

    const open = () => {
      render(<><div id="heading">Chat LLM</div><LLMSelector mode="chat" labelledBy="heading" /><button>After</button></>)
      const trigger = screen.getByRole('button', { name: 'Chat LLM model-two' })
      expect(trigger).toHaveAttribute('aria-expanded', 'false')
      fireEvent.click(trigger)
      expect(trigger).toHaveAttribute('aria-expanded', 'true')
      return { trigger, menu: screen.getByRole('group', { name: 'Chat LLM' }) }
    }

    it('opens on the current entry, right after the trigger, and chooses with a button', () => {
      const { trigger, menu } = open()
      const entry = within(menu).getByRole('button', { name: /^model-two/ })
      expect(entry).toHaveFocus()
      expect(entry).toHaveAttribute('aria-current', 'true')
      expect(trigger.nextElementSibling).toBe(menu)

      fireEvent.keyDown(entry, { key: 'ArrowUp' })
      const other = within(menu).getByRole('button', { name: /^model-one/ })
      expect(other).toHaveFocus()
      expect(other).not.toHaveAttribute('aria-current')
      fireEvent.click(other)
      expect(useConfigStore.getState().selectedChatConfigId).toBe(1)
      expect(menu).not.toBeInTheDocument()
      expect(trigger).toHaveFocus()
    })

    it('closes only the menu with Escape, and when the focus moves on', () => {
      const { trigger, menu } = open()
      fireEvent.keyDown(document.activeElement, { key: 'Escape' })
      expect(menu).not.toBeInTheDocument()
      expect(trigger).toHaveFocus()
      expect(onDocumentKey).not.toHaveBeenCalled()

      fireEvent.keyDown(trigger, { key: 'Escape' })
      expect(onDocumentKey).toHaveBeenCalledOnce()

      fireEvent.click(trigger)
      act(() => screen.getByRole('button', { name: 'After' }).focus())
      expect(screen.queryByRole('group')).toBeNull()
      expect(screen.getByRole('button', { name: 'After' })).toHaveFocus()
    })

    it('keeps the focus in the menu while an entry is deleted', async () => {
      const { menu } = open()
      const remove = () => fireEvent.click(within(menu).getByRole('button', { name: 'Delete configuration model-one' }))
      remove()
      expect(within(menu).getByRole('button', { name: 'Cancel' })).toHaveFocus()
      fireEvent.click(document.activeElement)
      expect(within(menu).getByRole('button', { name: /^model-one/ })).toHaveFocus()

      remove()
      fireEvent.click(within(menu).getByRole('button', { name: 'Confirm delete model-one' }))
      await waitFor(() => expect(within(menu).queryByRole('button', { name: /^model-one/ })).toBeNull())
      expect(within(menu).getByRole('button', { name: /^model-two/ })).toHaveFocus()
    })

    it.each(['Edit configuration model-one', 'Add LLM Configuration'])('leaves the trigger focused for the dialog to return to (%s)', name => {
      const { trigger, menu } = open()
      fireEvent.click(within(menu).getByRole('button', { name }))
      expect(screen.getByText('adds an entry')).toBeTruthy()
      expect(trigger).toHaveFocus()
    })
  })

  describe('names of entries', () => {
    const show = (...configs) => {
      useAuthStore.setState({ multiuser: false })
      useConfigStore.setState({
        configs: configs.map((config, index) => ({ id: index + 1, provider: 'vllm', model: 'ds41', ...config })),
        selectedExtractionConfigId: 1,
      })
      render(<LLMSelector />)
      const trigger = screen.getByRole('button')
      fireEvent.click(trigger)
      const entries = screen.getAllByRole('listitem').map(item => within(item).getAllByRole('button')[0].firstElementChild.textContent)
      return [trigger.textContent, ...entries]
    }

    it('shows a name in the menu, and in the trigger only when the model occurs twice', () => {
      expect(show({ name: 'GPU server' }, { model: 'other', name: 'other' })).toEqual(['ds41', 'ds41 · GPU server', 'other'])
    })

    it('does not repeat a model that is part of the name', () => {
      expect(show({ name: 'ds41 (GPU server)' }, { name: 'ds41', endpoint: 'http://user:secret@gpu02:8000/v1' }))
        .toEqual(['ds41 (GPU server)', 'ds41 (GPU server)', 'ds41 · gpu02:8000'])
    })

    it.each(['ds41', 'vllm', 'vLLM / ds41', 'vllm-ds41', 'vllm (default)', 'Vllm (server environment)', '', null])(
      'ignores a name that was filled in automatically (%s)', name => {
        expect(show({ name })).toEqual(['ds41', 'ds41'])
      })

    it('identifies profiles when model, name, and host still collide', () => {
      expect(show(
        { name: 'Lab', endpoint: 'http://user:secret@gpu01:8000/team1?token=hidden' },
        { name: 'Lab', endpoint: 'http://gpu01:8000/team2' },
      )).toEqual(['#1 · ds41 · Lab · gpu01:8000', '#1 · ds41 · Lab · gpu01:8000', '#2 · ds41 · Lab · gpu01:8000'])
      for (const id of [1, 2]) {
        expect(within(screen.getByRole('list')).getByRole('button', { name: name => name.startsWith(`#${id} · ds41 · Lab · gpu01:8000`) })).toBeVisible()
      }
    })

    it('tells entries with the same name apart by host, else by provider', () => {
      expect(show({ name: 'Lab', endpoint: 'gpu01:8000' }, { name: 'Lab', endpoint: 'http://gpu02:8000' }, { provider: 'openai', has_key: true }))
        .toEqual(['ds41 · Lab · gpu01:8000', 'ds41 · Lab · gpu01:8000', 'ds41 · Lab · gpu02:8000', 'ds41 · openai'])
    })
  })
})
