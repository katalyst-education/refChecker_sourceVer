// The server stores each observation for 24 hours and shares it with every
// user of the same connection; it only probes the databases again after that
// or on "Check again". Asking it is cheap, so the browser keeps an answer
// only briefly (to merge views opening together) and asks again on opening
// a view, returning to the window, and every few minutes while one is open,
// so another user's newer check shows up here too.
export const DATABASE_HEALTH_TTL_MS = 60 * 1000
export const DATABASE_HEALTH_POLL_MS = 5 * 60 * 1000
export const DATABASE_HEALTH_STALE_MS = 24 * 60 * 60 * 1000

export function healthProviders(value) {
  if (typeof value === 'string') {
    try { return healthProviders(JSON.parse(value)) } catch { return [] }
  }
  const providers = Array.isArray(value) ? value : value?.providers
  return Array.isArray(providers) ? providers.filter(row => row && typeof row === 'object') : []
}

const STATUS = {
  ok: { label: 'Available', tone: 'success', symbol: '✓' },
  available: { label: 'Available', tone: 'success', symbol: '✓' },
  no_match: { label: 'Inconclusive', tone: 'warning', symbol: '?' },
  inconclusive: { label: 'Inconclusive', tone: 'warning', symbol: '?' },
  rate_limited: { label: 'Rate limited', tone: 'warning', symbol: '◷' },
  credentials: { label: 'Credentials need attention', tone: 'error', symbol: '!' },
  failed: { label: 'Unreachable', tone: 'error', symbol: '!' },
  timeout: { label: 'Timed out', tone: 'error', symbol: '!' },
  unreachable: { label: 'Unreachable', tone: 'error', symbol: '!' },
  disabled: { label: 'Disabled', tone: 'muted', symbol: '—' },
  unconfigured: { label: 'Unconfigured', tone: 'muted', symbol: '—' },
  checking: { label: 'Checking…', tone: 'muted', symbol: '◷' },
}

const FAILURE_LABELS = {
  access_restricted: 'Access restricted',
  invalid_response: 'Invalid response',
  unexpected_status: 'Unexpected response',
  endpoint_unavailable: 'Endpoint unavailable',
  request_error: 'Request rejected',
  service_error: 'Service error',
  schema: 'Invalid snapshot',
  missing_file: 'Missing snapshot',
  local_read: 'Snapshot unreadable',
  initialization: 'Initialization failed',
  unsupported_client: 'Client update needed',
}

export function providerStatus(provider) {
  if (provider?.status === 'failed' && FAILURE_LABELS[provider.reason]) {
    return { ...STATUS.failed, label: FAILURE_LABELS[provider.reason] }
  }
  return STATUS[provider?.status] || { label: 'Unchecked', tone: 'muted', symbol: '—' }
}

export function isHealthIssue(provider) {
  return provider?.enabled !== false && ['warning', 'error'].includes(providerStatus(provider).tone)
}

export function summarizeHealth(providers) {
  const active = providers.filter(provider => provider.enabled !== false && !['disabled', 'unconfigured'].includes(provider.status))
  return {
    active,
    available: active.filter(provider => ['ok', 'available'].includes(provider.status)).length,
    issues: providers.filter(isHealthIssue),
    inactive: providers.filter(provider => !active.includes(provider)),
  }
}

// One wording for every database count in the interface (start page,
// availability drawer, deep search): "14 of 16 active sources available",
// "3 of 12 active sources searched", "12 active sources searched".
export function sourceCountText(count, total, verb) {
  const noun = ((total ?? count) === 1 ? 'active source' : 'active sources')
  return (total != null ? count + ' of ' + total : String(count)) + ' ' + noun + ' ' + verb
}

// Colour for the "X of Y available" text: green at 75 % or more,
// yellow from 45 % up to 75 %, red below 45 %.
export function availabilityTone(available, total) {
  if (!total) return 'muted'
  const ratio = available / total
  if (ratio >= 0.75) return 'success'
  if (ratio >= 0.45) return 'warning'
  return 'error'
}

export function observationTime(value) {
  if (!value) return null
  const ms = typeof value === 'number' ? (value < 1e12 ? value * 1000 : value) : Date.parse(value)
  return Number.isFinite(ms) ? ms : null
}

export function healthCheckedAt(snapshot, fallback = null) {
  const times = healthProviders(snapshot).map(provider => observationTime(provider.checked_at)).filter(value => value != null)
  return observationTime(snapshot?.checked_at) ?? (times.length ? Math.min(...times) : fallback)
}

export function healthAgeLabel(checkedAt, now = Date.now()) {
  if (!checkedAt) return 'Awaiting first check'
  const seconds = Math.max(0, Math.floor((now - checkedAt) / 1000))
  if (seconds < 10) return 'Checked just now'
  if (seconds < 60) return `Checked ${seconds} seconds ago`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `Checked ${minutes} minute${minutes === 1 ? '' : 's'} ago`
  return `Checked ${new Date(checkedAt).toLocaleString()}`
}
