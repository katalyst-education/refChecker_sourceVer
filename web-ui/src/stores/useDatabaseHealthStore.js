import { create } from 'zustand'
import * as api from '../utils/api'
import { useKeyStore } from './useKeyStore'
import { useAuthStore } from './useAuthStore'
import { useSettingsStore } from './useSettingsStore'
import { DATABASE_HEALTH_TTL_MS, healthCheckedAt, healthProviders } from '../utils/databaseHealth'

let pending = null
let currentContext = null
let requestVersion = 0

export function databaseSettingsSignature(settings = {}) {
  return JSON.stringify(Object.entries(settings)
    .filter(([name]) => /database|db_path|contact_email|openalex|crossref|springer|semantic_scholar|paperclip|google_books|open_library|econbiz|dnb|tib|zdb/.test(name))
    .map(([name, setting]) => [name, setting?.value ?? setting])
    .sort(([a], [b]) => a.localeCompare(b)))
}

// Credential values remain in this private in-memory request identity.
function contextSignature() {
  const auth = useAuthStore.getState()
  const keys = useKeyStore.getState()
  return JSON.stringify([
    auth.user?.id ?? null, auth.authRequired, auth.multiuser,
    ...['semantic_scholar', 'google_books', 'springer_nature', 'paperclip'].map(provider => keys.getKey(provider)),
    databaseSettingsSignature(useSettingsStore.getState().settings),
  ])
}

// Observations are stored on the server (24 hours, shared by every user of
// the same connection); the browser keeps only the last answer in memory.
// An earlier version saved one in localStorage; remove it.
try { localStorage.removeItem('refchecker.databaseHealth') } catch { /* storage unavailable */ }

export const useDatabaseHealthStore = create((set, get) => ({
  providers: [],
  checkedAt: null,
  receivedAt: 0,
  loading: false,
  error: null,

  refresh: ({ force = false } = {}) => {
    const context = contextSignature()
    if (context !== currentContext) {
      currentContext = context
      requestVersion += 1
      pending = null
      set({ providers: [], checkedAt: null, receivedAt: 0, error: null, loading: false })
    }
    if (pending) return pending
    if (!force && get().receivedAt && Date.now() - get().receivedAt < DATABASE_HEALTH_TTL_MS) {
      return Promise.resolve(get().providers)
    }
    const version = ++requestVersion
    // A background re-ask keeps the shown result instead of flashing "Checking…".
    if (force || !get().receivedAt) set({ loading: true, error: null })
    pending = Promise.resolve().then(() => api.checkDatabaseHealth({ force }))
      .then(response => {
        if (version !== requestVersion) return []
        const snapshot = response?.data
        if (!Array.isArray(snapshot?.providers)) throw new Error('Invalid availability response')
        const providers = healthProviders(snapshot)
        set({ providers, checkedAt: healthCheckedAt(snapshot, Date.now()), receivedAt: Date.now(), loading: false, error: null })
        return providers
      })
      .catch(() => {
        if (version === requestVersion) {
          set({ loading: false, error: 'Database availability could not be checked. Verification can continue.' })
        }
        return []
      })
      .finally(() => { if (version === requestVersion) pending = null })
    return pending
  },

  invalidate: () => {
    requestVersion += 1
    pending = null
    currentContext = null
    set({ providers: [], checkedAt: null, receivedAt: 0, loading: false, error: null })
  },
}))
