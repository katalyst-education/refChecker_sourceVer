import axios from 'axios'
import { logger } from './logger'
import { useKeyStore } from '../stores/useKeyStore'

const api = axios.create({
  baseURL: '/api',
  // 90 s default. v0.7.46: bumped from 30 s because /history queries
  // started timing out at the FE while a giant batch was concurrently
  // writing to SQLite. The backend itself still has per-endpoint
  // timeouts; this just gives the FE more patience before declaring
  // a request lost.
  timeout: 90000,
  withCredentials: true, // send rc_auth cookie on every request
})

// Private folder notes and validation responses must never enter debug logs.
const isFolderRequest = (url) => /^\/folders(?:[/?]|$)/.test(url || '')
const loggedRoute = (url) => isFolderRequest(url) ? '/folders/*' : url
// Nor may the keys that accompany a new run of a saved check or a question about it.
const isPrivateRequest = (url) => isFolderRequest(url) || /^\/recheck\/|\/(?:reextract-errors|summarize|chat)$/.test(url || '')

// Request interceptor for logging
api.interceptors.request.use(
  (config) => {
    if (isPrivateRequest(config.url)) {
      logger.debug('API', config.method?.toUpperCase() + ' ' + loggedRoute(config.url))
      return config
    }
    logger.debug('API', `${config.method?.toUpperCase()} ${config.url}`,
      config.url === '/databases/health' ? { force: config.data?.force === true } : config.data)
    return config
  },
  (error) => {
    if (isPrivateRequest(error.config?.url)) logger.error('API', 'Request error from ' + loggedRoute(error.config.url))
    else logger.error('API', 'Request error', error)
    return Promise.reject(error)
  }
)

// Response interceptor: logging + 401 handler
api.interceptors.response.use(
  (response) => {
    logger.debug('API', `Response ${response.status} from ${loggedRoute(response.config.url)}`)
    return response
  },
  (error) => {
    if (error.response?.status === 401) {
      window.dispatchEvent(new CustomEvent('auth:unauthorized'))
    }
    if (isPrivateRequest(error.config?.url)) {
      logger.error('API', 'Error from ' + loggedRoute(error.config.url), { status: error.response?.status })
    } else {
      logger.error('API', `Error from ${error.config?.url}`, error.response?.data || error.message)
    }
    return Promise.reject(error)
  }
)

// No-op kept for backward compat (tests may reference it)
export const setAuthToken = (_token) => {}

// Health check
// Fast-timeout endpoints (v0.7.54 per full-stack review): if the
// backend is unreachable the splash spinner / status bar must
// fail-fast, not hang for the 90 s default. 5 s for liveness probes,
// 8 s for auth bootstrap.
export const health = () => api.get('/health', { timeout: 5000 })

// The same browser-scoped provider credentials accompany reference checks.
export const databaseCredentials = () => {
  const keys = useKeyStore.getState()
  return Object.fromEntries(
    ['semantic_scholar', 'google_books', 'springer_nature', 'paperclip']
      .map(provider => [`${provider}_api_key`, keys.getKey(provider)])
      .filter(([, value]) => value),
  )
}
export const checkDatabaseHealth = ({ force = false } = {}) =>
  api.post('/databases/health', { force, ...databaseCredentials() }, { timeout: 35000 })

// -----------------------------------------------------------------------
// Auth endpoints
// -----------------------------------------------------------------------
export const getAuthProviders = () => api.get('/auth/providers')
export const getAuthMe = () => api.get('/auth/me', { timeout: 8000 })
export const authLogout = () => api.post('/auth/logout')

// Local, user-controlled browser session for sources behind institutional
// login. Credentials stay in the browser; the API only receives source URLs.
export const getAuthenticatedSourceSession = () => api.get('/authenticated-sources/session')
export const beginAuthenticatedSourceSession = (url) =>
  api.post('/authenticated-sources/session', { url }, { timeout: 60000 })
export const completeAuthenticatedSourceSession = (url) =>
  api.post('/authenticated-sources/session/complete', { url }, { timeout: 60000 })
export const closeAuthenticatedSourceSession = () =>
  api.delete('/authenticated-sources/session')
// In-app multi-user / OAuth enablement (Settings → Enable accounts & Teams).
// getAuthConfig returns presence/state only (never secret values); setAuthConfig
// persists creds + the multiuser flag for the next backend start.
export const getAuthConfig = () => api.get('/auth/config')
export const setAuthConfig = (config) => api.put('/auth/config', config)

// User-scoped UI preferences
export const getUserPreferences = () => api.get('/user/preferences')
export const updateUserPreferences = (preferences) => api.put('/user/preferences', preferences)

// Teams (issue #66): create + list my teams, list + add members.
export const getTeams = () => api.get('/teams')
export const createTeam = (name) => api.post('/teams', { name })
export const getTeamMembers = (teamId) => api.get(`/teams/${teamId}/members`)
export const addTeamMember = (teamId, { email, user_id, role } = {}) =>
  api.post(`/teams/${teamId}/members`, { email, user_id, role })
export const removeTeamMember = (teamId, userId) =>
  api.delete(`/teams/${teamId}/members/${userId}`)
export const leaveTeam = (teamId) => api.post(`/teams/${teamId}/leave`)
export const getTeamActivity = (teamId) => api.get(`/teams/${teamId}/activity`)
// R26: checks shared with a team, and sharing a single check / whole batch.
export const getTeamChecks = (teamId) => api.get(`/teams/${teamId}/checks`)
export const shareCheckWithTeam = (checkId, teamId) =>
  api.post(`/checks/${checkId}/share`, { team_id: teamId })

// LLM Configurations
export const getLLMConfigs = () => api.get('/llm-configs')
export const createLLMConfig = (config) => api.post('/llm-configs', config)
export const updateLLMConfig = (id, config) => api.put(`/llm-configs/${id}`, config)
export const deleteLLMConfig = (id) => api.delete(`/llm-configs/${id}`)
export const setDefaultLLMConfig = (id) => api.post(`/llm-configs/${id}/set-default`)
export const validateLLMConfig = (config) => api.post('/llm-configs/validate', config)

// Semantic Scholar API Key management
export const validateSemanticScholarKey = (apiKey) => api.post('/settings/semantic-scholar/validate', { api_key: apiKey })
export const getSemanticScholarKeyStatus = () => api.get('/settings/semantic-scholar')
export const setSemanticScholarKey = (apiKey) => api.put('/settings/semantic-scholar', { api_key: apiKey })
export const deleteSemanticScholarKey = () => api.delete('/settings/semantic-scholar')

// Google Books final-resort book metadata lookup.
export const validateGoogleBooksKey = (apiKey) => api.post('/settings/google-books/validate', { api_key: apiKey })
export const getGoogleBooksKeyStatus = () => api.get('/settings/google-books')
export const setGoogleBooksKey = (apiKey) => api.put('/settings/google-books', { api_key: apiKey })
export const deleteGoogleBooksKey = () => api.delete('/settings/google-books')
export const validateSpringerNatureKey = (apiKey) => api.post('/settings/springer-nature/validate', { api_key: apiKey })
export const getSpringerNatureKeyStatus = () => api.get('/settings/springer-nature')
export const setSpringerNatureKey = (apiKey) => api.put('/settings/springer-nature', { api_key: apiKey })
export const deleteSpringerNatureKey = () => api.delete('/settings/springer-nature')

// Public contact detail included in the User-Agent for Open Library and
// other polite-pool metadata requests. This is not an API key.
export const getContactEmail = () => api.get('/settings/contact-email')
export const setContactEmail = (contactEmail) => api.put('/settings/contact-email', { contact_email: contactEmail })
export const deleteContactEmail = () => api.delete('/settings/contact-email')

// Paperclip secondary verification tier — biomedical full-text +
// arXiv. Single-user mode stores the key in the local database; multi-user
// mode keeps it in the browser key cache and sends it per request.
export const getPaperclipKeyStatus = () => api.get('/settings/paperclip')
export const setPaperclipKey = (apiKey) => api.put('/settings/paperclip', { api_key: apiKey })
export const deletePaperclipKey = () => api.delete('/settings/paperclip')

// Check operations
export const startCheck = (formData) => api.post('/check', formData, {
  headers: { 'Content-Type': 'multipart/form-data' },
  timeout: 0, // No timeout for file uploads
})

// Reference files of a check: the sources that the document cites.
export const getCheckAttachments = (checkId) => api.get('/check/' + checkId + '/attachments')
export const addCheckAttachments = (checkId, formData) => api.post('/check/' + checkId + '/attachments', formData, {
  headers: { 'Content-Type': 'multipart/form-data' },
  timeout: 0,
})
export const removeCheckAttachment = (checkId, id) => api.delete('/check/' + checkId + '/attachments/' + id)
export const assignCheckAttachment = (checkId, id, refUid) => api.put('/check/' + checkId + '/attachments/' + id + '/reference', { ref_uid: refUid })
export const checkAttachmentUrl = (checkId, id, { download = false } = {}) =>
  '/api/check/' + checkId + '/attachments/' + id + '/file' + (download ? '?download=true' : '')

export const startBatchCheck = (payload) => api.post('/check/batch', payload, {
  timeout: 0,
})

export const startBatchFileCheck = (formData) => api.post('/check/batch/files', formData, {
  headers: { 'Content-Type': 'multipart/form-data' },
  timeout: 0,
})

export const cancelCheck = (sessionId) => api.post(`/cancel/${sessionId}`)
export const cancelBatch = (batchId) => api.post(`/cancel/batch/${batchId}`)
export const getBatch = (batchId) => api.get(`/batch/${batchId}`)

// History operations
export const getHistory = (limit = 50) => api.get('/history', { params: { limit } })
export const getCheckDetail = (id) => api.get(`/history/${id}`)
export const deleteCheck = (id) => api.delete(`/history/${id}`)
export const updateCheckLabel = (id, label) => api.patch(`/history/${id}`, { custom_label: label })
export const updateBatchLabel = (batchId, label) => api.patch(`/batch/${batchId}`, { batch_label: label })
// R26: share the whole batch with a team (team_id 0 unshares) via the extended PATCH.
export const shareBatchWithTeam = (batchId, teamId) =>
  api.patch(`/batch/${batchId}`, { team_id: teamId })
// `keys`: the profile and keys of this browser, see savedCheckLlm and databaseCredentials.
export const recheck = (id, keys) => api.post(`/recheck/${id}`, keys)
export const recheckBatch = (batchId, keys) => api.post(`/recheck/batch/${batchId}`, keys)

// Private folders (independent of batch and history).
export const getFolders = (signal) => api.get('/folders', { signal })
export const createFolder = (body) => api.post('/folders', body)
export const renameFolder = (id, name) => api.patch('/folders/' + id, { name })
export const getFolderChecks = (id, signal) => api.get('/folders/' + id + '/checks', { signal })
export const moveFolderChecks = (id, checkIds) => api.put('/folders/' + id + '/checks', { check_ids: checkIds })
export const unlinkFolderCheck = (id, checkId) => api.delete('/folders/' + id + '/checks/' + checkId)

export const exportFolderFile = (id, fmt) => api.get('/folders/' + id + '/export', {
  params: { fmt }, responseType: 'blob', timeout: 120000,
})

// Admin operations
export const clearCache = () => api.delete('/admin/cache')
export const clearCachedFiles = () => api.delete('/admin/cache-files')

// Admin analytics panel. `days = 0` means "all time" for every one of these.
// Sessions are synthesized from check timestamps (there is no sessions table),
// so the user drill-down is scoped by user id rather than a session id.
export const getAdminOverview = (days = 30) =>
  api.get('/admin/insights/overview', { params: { days } })
export const getAdminUsers = (days = 30, limit = 100, activeOnly = false) =>
  api.get('/admin/insights/users', { params: { days, limit, active_only: activeOnly } })
export const getAdminPapers = (days = 30, limit = 100) =>
  api.get('/admin/insights/papers', { params: { days, limit } })
export const getAdminUserSessions = (userId, days = 30, gapMinutes = 30) =>
  api.get(`/admin/insights/users/${userId}/sessions`, {
    params: { days, gap_minutes: gapMinutes },
  })
export const getAdminCheckDetail = (checkId) => api.get(`/admin/insights/checks/${checkId}`)

// Local database downloader (used by the desktop app's first-run flow)
export const triggerDatabaseDownload = (payload) => api.post('/databases/download', payload)
export const getDatabaseDownloadStatus = () => api.get('/databases/download/status')
export const cancelDatabaseDownload = (database) => api.post('/databases/download/cancel', { database })
// Admin-only: whether the local databases exist and how stale they are. This is
// the only view of the local DB in multi-user mode, where db_path is hidden.
export const getDatabaseStatus = () => api.get('/databases/status')

// One-click "use default location" for cache_dir / db_path
export const autoCreatePath = (setting) =>
  api.post('/settings/auto-create-path', { setting })

// Live model lookup for the LLM config modal (combobox source)
export const listLLMModels = (provider, api_key, endpoint) =>
  api.post('/llm-configs/models', { provider, api_key, endpoint })

// Global identity-keyed reference cache ("Seen References" tab)
// `status` ('verified' | 'unverified') narrows the page on the server.
// With a check id only the rows of that check are listed; `stays` marks those
// its removal keeps, and `check` counts both kinds.
export const listSeenReferences = (limit = 200, offset = 0, q = null, status = null, checkId = null) =>
  api.get('/references/seen', { params: { limit, offset, ...(q ? { q } : {}), ...(status ? { status } : {}), ...(checkId ? { check_id: checkId } : {}) },
    ...(checkId ? { timeout: 120000 } : {}) })
// The checks the library can be filtered by, newest first: { checks: [{ id, title, timestamp }] }.
export const listLibraryChecks = () => api.get('/references/seen/checks')
// Journal/venue metadata for the venue-name hover (OpenAlex /sources + DOAJ
// guidelines). Soft-fails to { available: false }; never fabricates.
export const getVenueProfile = ({ venue_id = null, issn = null, venue_name = null } = {}) =>
  api.post('/venues/profile', { venue_id, issn, venue_name }, { timeout: 12000 })

// Enriched Semantic Scholar author profile for the hover card (cached server-side).
// Author profile for the hover card. Accepts a Semantic Scholar id (string) or
// { author_id, openalex_id } — OpenAlex is the fallback for non-S2 authors so
// h-index and citation counts are available.
export const fetchAuthorProfile = (idOrOpts) => {
  const body = typeof idOrOpts === 'string'
    ? { author_id: String(idOrOpts) }
    : { author_id: idOrOpts?.author_id ? String(idOrOpts.author_id) : null, openalex_id: idOrOpts?.openalex_id || null }
  return api.post('/authors/profile', body, { timeout: 15000 })
}

// R10 (A3): resolve a SINGLE high-confidence profile for an ID-less author from
// a bare name PLUS the citing paper's title/year. The backend only returns a
// match when the author actually appears on a work matching the title — a miss
// returns { available: false } (never a guess). Used by the AuthorChip "Find
// profile" action for authors with no s2_author_id / openalex_id.
export const findAuthorProfile = ({ name, title = null, year = null } = {}) =>
  api.post('/authors/find', { name, title, year }, { timeout: 15000 })

// Locate target texts (citation contexts / find queries) in the native
// PDF -> per-target page + normalized rects, for highlight overlays.
export const locatePdfSpans = (checkId, targets) =>
  api.post(`/preview/${checkId}/locate`, { targets }, { timeout: 30000 })

// Share / export.
export const exportCheckHtml = (checkId) =>
  api.get(`/export/${checkId}/html`, { responseType: 'blob', timeout: 30000 })
// Multi-format export: fmt ∈ html|pdf|md|docx; corrections toggles suggested
// fixes in the reference list.
// summary (R48) = the FE's canonical buildReferenceSummary result; passing it
// makes the exported counts + citation-health byte-identical to the in-app
// Summary badge / report card (the server otherwise recomputes them and a
// style-suppressed warning could drift the verified/warning boundary).
const _exportParams = ({ fmt = 'html', corrections = false, summary, review_lists } = {}) => {
  const p = new URLSearchParams({ fmt, corrections: corrections ? 'true' : 'false' })
  if (review_lists?.length) p.set('review_lists', review_lists.join(','))
  if (summary && typeof summary === 'object') {
    try { p.set('summary', JSON.stringify(summary)) } catch { /* skip on cycles */ }
  }
  return p.toString()
}
export const getExportCapabilities = () => api.get('/export/capabilities', { timeout: 5000 })
export const exportCheckFile = (checkId, opts = {}) =>
  api.get(`/export/${checkId}/file?${_exportParams(opts)}`, { responseType: 'blob', timeout: 60000 })
export const exportBatchFile = (batchId, opts = {}) =>
  api.get(`/export/batch/${batchId}/file?${_exportParams(opts)}`, { responseType: 'blob', timeout: 120000 })
// Citation health + retraction (real signals).
export const getCheckHealth = (checkId) => api.get(`/check/${checkId}/health`, { timeout: 15000 })
export const getCheckRetractions = (checkId) => api.get(`/check/${checkId}/retractions`, { params: { wait: false } })
export const getCitationIntegrity = (checkId) => api.get(`/check/${checkId}/citation-integrity`, { timeout: 60000 })
export const recheckCitationIntegrity = (checkId) => api.post(`/check/${checkId}/citation-integrity`, null, { timeout: 60000 })
// Grounded Chat-with-PDF + Summarize (EPIC-D). Answers ONLY from the article's
// own text; abstains honestly when the article does not state something. The
// optional config carries {llm_config_id, provider, model, api_key}.
export const getArticleSummary = (checkId, config = {}) =>
  api.post(`/check/${checkId}/summarize`, config, { timeout: 120000 })
export const postArticleChat = (checkId, messages, config = {}) =>
  api.post(`/check/${checkId}/chat`, { ...config, messages }, { timeout: 120000 })
// R43 — per-reference chat grounded in the reference's OWN fetched full text.
// Resolves the cited reference's open-access PDF (arXiv → OpenAlex
// best_oa_location / Unpaywall), downloads + extracts it, and returns
// { source:'pdf', grounding:<full_text> } when real text was fetched, else
// { source:'tldr', grounding:null } so the UI keeps the TL;DR-only disclaimer.
// HONESTY: only real fetched text — never fabricated.
export const postReferenceFulltext = (checkId, reference) =>
  api.post(`/check/${checkId}/reference-fulltext`, {
    doi: reference?.doi || null,
    verified_doi: reference?.verified_doi || null,
    arxiv_id: reference?.arxiv_id || null,
    title: reference?.title || null,
    enrichment: reference?.enrichment || null,
  }, { timeout: 90000 })
// Per-check edit endpoints (Add/Remove citation, regenerate health stats)
export const addReferenceToCheck = (checkId, payload) =>
  api.post(`/history/${checkId}/references`, payload)
export const removeReferenceFromCheck = (checkId, refId) =>
  api.delete(`/history/${checkId}/references/${encodeURIComponent(refId)}`)
export const restoreReferenceToCheck = (checkId, refId) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/restore`)
export const moveReferenceReviewList = (checkId, refId, destination) =>
  api.patch(`/history/${checkId}/references/${encodeURIComponent(refId)}/review-list`, { destination })
export const createReferenceList = (checkId, name) =>
  api.post(`/history/${checkId}/reference-lists`, { name })
export const renameReferenceList = (checkId, listId, name) =>
  api.patch(`/history/${checkId}/reference-lists/${encodeURIComponent(listId)}`, { name })
export const deleteReferenceList = (checkId, listId) =>
  api.delete(`/history/${checkId}/reference-lists/${encodeURIComponent(listId)}`)
export const suggestAlternativeReference = (checkId, refId) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/suggest-alternative`)
export const investigateReferenceSuggestion = (checkId, refId, candidate) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/investigate-suggestion`, candidate, { timeout: 0 })
export const getReferenceInvestigations = (checkId, refId) =>
  api.get(`/history/${checkId}/references/${encodeURIComponent(refId)}/investigations`)
export const verifyReferenceInCheck = (checkId, refId, opts = {}) =>
  api.post(
    `/history/${checkId}/references/${encodeURIComponent(refId)}/verify`,
    opts,
    // A forced search waits for every configured database. One database can
    // legitimately consume more than the shared 90 s client timeout through
    // its own bounded retries, while the server continues processing. Let the
    // database-level timeouts govern this explicit long-running operation.
    opts.force_all_databases ? { timeout: 0 } : undefined,
  )
// Long-running re-verification is an accepted background operation. The POST
// only waits for the job record; ReferenceSearchManager receives completion.
export const startReferenceVerification = (checkId, refId, opts = {}) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/verify-async`, opts)
export const startReferenceReextraction = (checkId, keys) =>
  api.post(`/history/${checkId}/reextract-errors`, keys)
export const getReferenceReextractions = (checkId) =>
  api.get(`/history/${checkId}/reextract-errors`, { timeout: 10000 })
export const startReferenceSearch = (checkId, refId, payload = {}) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/search-all`, payload)
export const getReferenceSearch = (operationId) =>
  api.get(`/reference-searches/${encodeURIComponent(operationId)}`)
export const getActiveReferenceSearches = () => api.get('/reference-searches/active', { timeout: 10000 })
export const cancelReferenceSearch = (operationId) =>
  api.post(`/reference-searches/${encodeURIComponent(operationId)}/cancel`)
export const decideReferenceWarning = (checkId, refId, payload) =>
  api.post(`/history/${checkId}/references/${encodeURIComponent(refId)}/warning-decision`, payload)

export const getCitationComparisons = (checkId, refId) =>
  api.get(`/history/${checkId}/references/${encodeURIComponent(refId)}/citation-comparison`)

// Extracted body text of a check's source document — used by the in-document
// highlighter to show citation contexts in the source document. Larger papers
// can take a moment to extract, so give it a generous budget.
export const getPaperText = (checkId) =>
  api.get(`/paper-text/${checkId}`, { timeout: 60000 })

// Fetch the original source PDF bytes (for native PDF.js rendering). Goes
// through axios (cookies/auth) and returns an ArrayBuffer; 404 when the source
// isn't a PDF (the viewer then falls back to the extracted-text view).
export const getPaperPdf = (checkId) =>
  api.get(`/paper-pdf/${checkId}`, { responseType: 'arraybuffer', timeout: 60000 })

// Resolve a DOI to title/authors/year/venue via CrossRef
export const resolveDoi = (doi) =>
  api.get('/doi/resolve', { params: { doi } })

// Best-effort DOI -> OCLC via Wikidata SPARQL. Cached server-side
// and returns `{ oclc: null }` when no match (typical: article-level
// hit rate is <10%; books / journal-level entries do much better).
export const lookupOclc = (doi) =>
  api.get('/oclc-lookup', { params: { doi } })

// Clear the global Seen References cache
export const clearSeenReferences = () =>
  api.delete('/references/seen')

// "Remove from Library": drop a single reference from the global
// Seen-References cache. When the ref
// already carries an `identity_key` (Seen-Refs library rows do), delete by
// path; otherwise POST the reference body so the server resolves the same
// identity key the add/upsert path computes. Returns { removed: bool }.
export const removeSeenReference = (reference) => {
  const ref = reference && typeof reference === 'object' ? reference : {}
  const identityKey = ref.identity_key
  if (identityKey) {
    return api.delete(`/references/seen/${encodeURIComponent(identityKey)}`)
  }
  return api.post('/references/seen/remove', { reference: ref })
}

// Take the references of one check out of the library: rows only this check
// contained are deleted, rows other checks have seen stay. The preview changes
// nothing. Both return { removed, kept, skipped? }; the preview also returns
// an ETag, which must be sent unchanged in If-Match to execute that plan.
export const previewCheckLibraryRemoval = (checkId) =>
  api.get(`/check/${checkId}/library-references`, { timeout: 120000 })
export const removeCheckFromLibrary = (checkId, etag) =>
  api.delete(`/check/${checkId}/library-references`, { timeout: 120000, headers: { 'If-Match': etag } })

// Manually re-run the Seen-Refs backfill from check_history. Returns
// diagnostic counters (walked / inserted / updated / skipped) so the
// FE can show the user whether their checks ARE producing new identity
// keys or whether the count is genuinely stuck. Can take a few seconds
// on libraries with thousands of historic checks — give it a longer
// budget than the default 30s.
export const backfillSeenReferences = () =>
  api.post('/references/seen/backfill', null, { timeout: 120000 })

// Presence WebSocket factory (issue #67) — connects to a shared room
// (batch/check id) so team members viewing the same batch see each other.
// Cookie auth is sent automatically by the browser for same-origin WS.
export const createPresenceWebSocket = (roomId, handlers) => {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const host = window.location.host
  const wsUrl = `${protocol}//${host}/api/ws/presence/${encodeURIComponent(roomId)}`

  const ws = new WebSocket(wsUrl)
  ws.onopen = () => handlers.onOpen?.()
  ws.onmessage = (event) => {
    try {
      handlers.onMessage?.(JSON.parse(event.data))
    } catch (e) {
      logger.error('Presence', 'Failed to parse message', e)
    }
  }
  ws.onerror = (error) => handlers.onError?.(error)
  ws.onclose = (event) => handlers.onClose?.(event)
  return ws
}

// WebSocket connection factory — cookie is sent automatically by browser for same-origin WS
export const createWebSocket = (sessionId, handlers) => {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const host = window.location.host
  const wsUrl = `${protocol}//${host}/api/ws/${sessionId}`
  
  logger.info('WebSocket', `Connecting to ${wsUrl}`)
  
  const ws = new WebSocket(wsUrl)
  
  ws.onopen = () => {
    logger.info('WebSocket', 'Connected')
    handlers.onOpen?.()
  }
  
  ws.onmessage = (event) => {
    try {
      const data = JSON.parse(event.data)
      logger.debug('WebSocket', `Message received: ${data.type}`, data)
      handlers.onMessage?.(data)
    } catch (e) {
      logger.error('WebSocket', 'Failed to parse message', e)
    }
  }
  
  ws.onerror = (error) => {
    logger.error('WebSocket', 'Error', error)
    handlers.onError?.(error)
  }
  
  ws.onclose = (event) => {
    logger.info('WebSocket', `Disconnected (code: ${event.code})`)
    handlers.onClose?.(event)
  }
  
  return ws
}

export default {
  health,
  getAuthProviders,
  getAuthMe,
  authLogout,
  getAuthenticatedSourceSession,
  beginAuthenticatedSourceSession,
  completeAuthenticatedSourceSession,
  closeAuthenticatedSourceSession,
  setAuthToken,
  getLLMConfigs,
  createLLMConfig,
  updateLLMConfig,
  deleteLLMConfig,
  setDefaultLLMConfig,
  validateLLMConfig,
  validateSemanticScholarKey,
  getSemanticScholarKeyStatus,
  setSemanticScholarKey,
  deleteSemanticScholarKey,
  getPaperclipKeyStatus,
  setPaperclipKey,
  deletePaperclipKey,
  startCheck,
  startBatchCheck,
  startBatchFileCheck,
  cancelCheck,
  cancelBatch,
  getHistory,
  getCheckDetail,
  deleteCheck,
  updateCheckLabel,
  updateBatchLabel,
  recheck,
  createWebSocket,
  clearCache,
  clearCachedFiles,
}

