import { afterEach, expect, it } from 'vitest'
import { useConfigStore } from '../stores/useConfigStore'
import { useKeyStore } from '../stores/useKeyStore'
import { getConfigApiKey, savedCheckLlm } from './savedCheckLlm'

const check = { llm_config_id: '21', llm_provider: 'openai', llm_model: 'synthetic' }
const profile = { id: 21, provider: 'openai', model: 'synthetic' }
const own = { endpoint: 'https://a.example.test/v1' }
const server = { endpoint: 'https://server.example.test/v1', endpoint_source: 'environment' }

afterEach(() => {
  useConfigStore.setState({ configs: [] })
  useKeyStore.setState({ keys: {} })
})

// The first start (InputSection) and a new run of the saved check pick the same key.
it.each([
  ['its own key', own, { 'llm:21': 'own-key', openai: 'general-key' }, 'own-key'],
  ['the general key without an endpoint', {}, { openai: 'general-key' }, 'general-key'],
  ['the general key with the endpoint of the server', server, { openai: 'general-key' }, 'general-key'],
  ['no general key with an own endpoint', own, { 'llm:22': 'general-key', openai: 'general-key' }, undefined],
])('uses %s', (_, endpoint, keys, expected) => {
  const config = { ...profile, ...endpoint }
  useConfigStore.setState({ configs: [config] })
  useKeyStore.setState({ keys })
  expect(getConfigApiKey(useKeyStore.getState(), config) || undefined).toBe(expected)
  expect(savedCheckLlm(check)).toEqual({ llm_config_id: 21, ...(expected ? { api_key: expected } : {}) })
})
