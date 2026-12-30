import { failureClassKey, failureClassLabel } from '../../utils/failureClasses'

// Formatting and small calculations for the Statistics page (admin insights API).

export const WINDOWS = [
  { label: '7 days', value: 7 },
  { label: '30 days', value: 30 },
  { label: '90 days', value: 90 },
  { label: 'All time', value: 0 },
]

export const num = (n) => (typeof n === 'number' ? n.toLocaleString('en-US') : '0')

// The API already returns percentages (see admin_insights._rate), so this must
// not scale again.
export const pct = (rate) => (typeof rate === 'number' ? rate.toFixed(1) + '%' : '—')

/**
 * Findings per 100 checked references ("3.7 per 100 references"). The API
 * counts single errors and warnings, and one reference can have several, so
 * this is a rate and not a share of the references.
 */
export const per100 = (findings, references) => (typeof findings === 'number' && references > 0
  ? ((findings / references) * 100).toFixed(1) + ' per 100 references' : null)

export const formatDuration = (seconds) => {
  if (seconds === null || seconds === undefined) return '—'
  if (seconds < 60) return seconds + 's'
  const m = Math.floor(seconds / 60)
  if (m < 60) return m + 'm ' + (seconds % 60) + 's'
  return Math.floor(m / 60) + 'h ' + (m % 60) + 'm'
}

/** Average check duration as minutes:seconds ("2:40"), like the design. */
export const formatMinutes = (ms) => {
  if (!ms) return '—'
  const seconds = Math.round(ms / 1000)
  return Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0')
}

export const formatTime = (ts) => {
  if (!ts) return '—'
  // Timestamps are stored as naive UTC ("YYYY-MM-DD HH:MM:SS").
  const parsed = new Date(ts.includes('T') ? ts : ts.replace(' ', 'T') + 'Z')
  return Number.isNaN(parsed.getTime()) ? ts : parsed.toLocaleString()
}

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']

/**
 * Format a YYYY-MM-DD bucket key as "Aug 10". Parsed by hand rather than via
 * new Date() so the label never shifts a day due to the local timezone.
 */
export function formatDayLabel(day) {
  if (typeof day !== 'string') return ''
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day.trim())
  if (!match) return day
  const month = MONTH_NAMES[Number(match[2]) - 1]
  return month ? month + ' ' + Number(match[3]) : day
}

/**
 * Pick which bars get an x-axis label so they never overlap. Always labels the
 * first and last day, then spaces the rest evenly.
 */
export function pickLabelIndices(count, maxLabels = 3) {
  if (count <= maxLabels) return Array.from({ length: count }, (_, i) => i)
  const step = Math.ceil((count - 1) / (maxLabels - 1))
  const indices = []
  for (let i = 0; i < count - 1; i += step) indices.push(i)
  indices.push(count - 1)
  // Drop the second-to-last label if crowding against the final one.
  if (indices.length > 1 && count - 1 - indices[indices.length - 2] < step / 2) indices.splice(indices.length - 2, 1)
  return indices
}

export const windowLabel = (days) => (days ? 'last ' + days + ' days' : 'all time')

// Readable names for the raw keys of the breakdowns; unknown keys are shown as sent.
const BREAKDOWN_LABELS = {
  source_types: { file: 'Uploaded file', upload: 'Uploaded file', text: 'Pasted text', url: 'URL', batch: 'Bulk', bulk: 'Bulk' },
  extraction_methods: { regex: 'Regex', llm: 'Language model', cascade: 'Cascade', bibtex: 'BibTeX' },
}

// Kinds whose raw keys fall into a fixed vocabulary: rows with the same key are merged.
const BREAKDOWN_KEYS = {
  failure_classes: { key: failureClassKey, label: failureClassLabel },
}

/** Breakdown rows with a readable label and their share of the total, largest first. */
export function breakdownRows(kind, rows) {
  const list = (rows || []).filter(row => row && row.count > 0)
  const total = list.reduce((sum, row) => sum + row.count, 0)
  const vocabulary = BREAKDOWN_KEYS[kind]
  const merged = new Map()
  for (const row of list) {
    const key = vocabulary ? vocabulary.key(row.name) : String(row.name)
    const label = vocabulary ? vocabulary.label(key) : BREAKDOWN_LABELS[kind]?.[key.toLowerCase()] || key
    const entry = merged.get(key) || { key, label, count: 0 }
    entry.count += row.count
    merged.set(key, entry)
  }
  return [...merged.values()]
    .map(entry => ({ ...entry, percent: Math.round((entry.count / total) * 100) }))
    .sort((a, b) => b.count - a.count)
}

/** Day with the most checks, or null when nothing ran. */
export function busiestDay(daily) {
  const top = (daily || []).reduce((best, day) => (day.checks > (best?.checks ?? 0) ? day : best), null)
  return top && top.checks > 0 ? top : null
}
