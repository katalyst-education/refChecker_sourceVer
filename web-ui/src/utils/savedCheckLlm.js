import { useConfigStore } from '../stores/useConfigStore'
import { useKeyStore } from '../stores/useKeyStore'

/**
 * The key this browser holds for an LLM profile, or null. The general key of the
 * provider does not go to an endpoint that the user entered in the profile.
 */
export function getConfigApiKey(keyStore, config) {
  if (!config) return null
  const ownEndpoint = config.endpoint && config.endpoint_source !== 'environment'
  return keyStore.getKey(`llm:${config.id}`) || (ownEndpoint ? null : keyStore.getKey(config.provider))
}

/** The profile and its browser key, as the server expects them in a request. */
export function llmRequest(config) {
  if (!config) return {}
  const key = getConfigApiKey(useKeyStore.getState(), config)
  return { llm_config_id: config.id, ...(key ? { api_key: key } : {}) }
}

/**
 * Profile and key to run a saved check with again. Older checks do not name
 * their profile: like the server, take the default of those with the same
 * provider and model, then the latest (the list comes newest first).
 */
export function savedCheckLlm(check) {
  if (!check?.llm_provider) return {}
  const { configs } = useConfigStore.getState()
  const matching = configs.filter(config =>
    config.provider === check.llm_provider && (config.model || null) === (check.llm_model || null))
  const config = check.llm_config_id
    ? configs.find(item => String(item.id) === String(check.llm_config_id))
    : matching.find(item => item.is_default) || matching[0]
  return llmRequest(config)
}
