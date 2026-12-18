// Keep in sync with src/refchecker/config/settings.py DEFAULT_EXTRACTION_MODELS
export const PROVIDERS = [
  { id: 'openai', name: 'OpenAI', defaultModel: 'gpt-4.1', requiresKey: true },
  { id: 'anthropic', name: 'Anthropic', defaultModel: 'claude-sonnet-4-6', requiresKey: true },
  { id: 'google', name: 'Google', defaultModel: 'gemini-3.1-flash-lite-preview', requiresKey: true },
  { id: 'azure', name: 'Azure OpenAI', defaultModel: 'gpt-4.1', requiresKey: true, requiresEndpoint: true },
  { id: 'vllm', name: 'vLLM (Local)', defaultModel: 'meta-llama/Llama-3.1-8B-Instruct', requiresKey: false, requiresEndpoint: true, isLocal: true },
  { id: 'lmstudio', name: 'LM Studio (Local)', defaultModel: '', requiresKey: false, requiresEndpoint: true, requiresModel: true, reasoningConfigurable: true, isLocal: true },
]

/** Only providers known to need an API key; local and unknown endpoints may run without one. */
export const providerRequiresKey = (providerId) => PROVIDERS.some(p => p.id === providerId && p.requiresKey)
