import { buildReferenceSummary, getEffectiveReferenceStatus, getReviewList, isSourceUnavailableReference } from '../../utils/referenceStatus'
import { filterIssuesForStyle } from '../../utils/formatters'

// Strip order from the design: problems first, then good, then open.
export const STRIP_STATUSES = ['error', 'warning', 'corrected', 'verified', 'unverified', 'pending']
export const STRIP_LABELS = {
  error: 'Error', warning: 'Warning', corrected: 'Corrected', verified: 'Verified',
  unverified: 'Unverified', pending: 'Not checked yet',
}
// One square per reference while it fits into ten 23-square lines.
export const STRIP_MAX_SQUARES = 230

const TERMINAL = ['completed', 'cancelled', 'error']
const LIVE = ['checking', 'in_progress']
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many)

const emptyCounts = () => Object.fromEntries(STRIP_STATUSES.map(status => [status, 0]))
const isNumber = value => typeof value === 'number' && Number.isFinite(value)
const count = value => (isNumber(value) ? value : 0)

/** Maps one reference to its strip square. */
export function stripStatus(reference, isComplete) {
  const status = getEffectiveReferenceStatus(reference, isComplete)
  if (status === 'error' || status === 'warning' || status === 'unverified') return status
  if (status === 'pending' || status === 'checking' || status === 'unchecked') return 'pending'
  return reference?.correction_applied === true ? 'corrected' : 'verified'
}

function styleFiltered(references, style) {
  return (references || []).map(reference => {
    if (!reference) return reference
    const errors = filterIssuesForStyle(reference.errors, reference, style)
    const warnings = filterIssuesForStyle(reference.warnings, reference, style)
    if (errors === reference.errors && warnings === reference.warnings) return reference
    return { ...reference, errors, warnings }
  })
}

/**
 * Chooses the same reference source as the selected Summary (live data while
 * the current check runs, the opened detail when it matches, otherwise the
 * saved history row) and summarises it for one Recent-checks row.
 */
export function summarizeCheck(item, sources = {}) {
  const { live = {}, selectedCheckId = null, selectedCheck = null, style } = sources
  const isCurrent = live.currentCheckId != null && live.currentCheckId === item.id
  const useLive = isCurrent && LIVE.includes(live.status)
  const saved = selectedCheckId === item.id && selectedCheck?.id === item.id ? selectedCheck : item
  const rawRefs = useLive && Array.isArray(live.references) && live.references.length > 0
    ? live.references : (Array.isArray(saved.results) ? saved.results : [])
  const references = styleFiltered(rawRefs, style)
  const stats = useLive && live.stats ? live.stats : saved
  const status = useLive ? 'in_progress' : (saved.status || item.status)
  const isComplete = TERMINAL.includes(status)
  const summary = buildReferenceSummary({ stats, references, isComplete })

  const counts = emptyCounts()
  const automated = references.filter(reference => reference && getReviewList(reference) === 'automated')
  for (const reference of automated) counts[stripStatus(reference, isComplete)] += 1
  // The shared summary includes successful corrections among verified references.
  let verified = Math.max(0, summary.references.verified - counts.corrected)
  if (!automated.length && summary.processedRefs > 0) {
    // Older rows without saved references: fall back to the stored counters.
    // Without a stored verified count, derive it like the Summary does
    // (MainPanel): processed references minus the stored issue counters.
    if (!isNumber(stats.refs_verified) && !isNumber(stats.verified_count)) {
      verified = Math.max(0, summary.processedRefs - count(stats.errors_count) - count(stats.warnings_count) - count(stats.unverified_count))
    }
    counts.error = summary.references.errors
    counts.warning = summary.references.warnings
    counts.unverified = Math.max(0, summary.references.unverified - summary.references.errors)
    counts.verified = verified
  }
  if (!isComplete) {
    const shown = STRIP_STATUSES.reduce((sum, key) => sum + counts[key], 0)
    counts.pending += Math.max(0, summary.totalRefs - shown)
  }
  const sourceUnavailable = automated.filter(isSourceUnavailableReference).length
  return {
    status,
    counts,
    totalRefs: summary.totalRefs,
    processedRefs: summary.processedRefs,
    verified,
    errors: summary.references.errors,
    warnings: summary.references.warnings,
    unverified: summary.references.unverified,
    // Unverified because a source did not answer, not because nothing was found.
    sourceUnavailable,
    provisional: LIVE.includes(status) ? sourceUnavailable : 0,
    corrected: counts.corrected,
    incompleteLists: saved.incomplete_extraction ? 1 : 0,
  }
}

/** Sums row summaries for a batch; documents count once each. */
export function summarizeBatch(summaries) {
  const counts = emptyCounts()
  const total = { totalRefs: 0, processedRefs: 0, verified: 0, errors: 0, warnings: 0, unverified: 0, sourceUnavailable: 0, provisional: 0, corrected: 0, incompleteLists: 0 }
  for (const summary of summaries) {
    for (const key of STRIP_STATUSES) counts[key] += summary.counts[key]
    for (const key of Object.keys(total)) total[key] += summary[key] ?? 0
  }
  const running = summaries.filter(summary => !TERMINAL.includes(summary.status)).length
  return {
    ...total,
    counts,
    status: running ? 'in_progress' : summaries.every(summary => summary.status === 'cancelled') ? 'cancelled'
      : summaries.every(summary => summary.status === 'error') ? 'error' : 'completed',
    documents: summaries.length,
    documentsDone: summaries.length - running,
    documentsWithQuestions: summaries.filter(summary => summary.errors + summary.warnings > 0).length,
    documentsMissing: summaries.filter(summary => summary.unverified > (summary.sourceUnavailable ?? 0)).length,
    documentsFailed: summaries.filter(summary => summary.status === 'error').length,
  }
}

/** Scales counts to at most `max` squares (largest remainder), keeping every non-empty status visible. */
export function scaleCounts(counts, max = STRIP_MAX_SQUARES) {
  const total = STRIP_STATUSES.reduce((sum, key) => sum + counts[key], 0)
  if (total <= max) return { counts, scaled: false }
  const exact = STRIP_STATUSES.map(key => [key, (counts[key] * max) / total])
  const result = Object.fromEntries(exact.map(([key, value]) => [key, counts[key] ? Math.max(1, Math.floor(value)) : 0]))
  let left = max - STRIP_STATUSES.reduce((sum, key) => sum + result[key], 0)
  for (const [key] of exact.filter(([key]) => counts[key]).sort((a, b) => (b[1] % 1) - (a[1] % 1))) {
    if (left <= 0) break
    result[key] += 1
    left -= 1
  }
  return { counts: result, scaled: true }
}

/** Groups history rows by batch, newest first, without the "new check" placeholder. */
export function groupHistory(history) {
  const groups = []
  const batches = new Map()
  for (const item of history) {
    if (!item || item.id === -1) continue
    if (item.batch_id) {
      if (!batches.has(item.batch_id)) {
        const group = { type: 'batch', key: 'batch:' + item.batch_id, batchId: item.batch_id, label: item.batch_label, items: [], timestamp: item.timestamp }
        batches.set(item.batch_id, group)
        groups.push(group)
      }
      batches.get(item.batch_id).items.push(item)
    } else {
      groups.push({ type: 'single', key: 'check:' + item.id, item })
    }
  }
  return groups
}

const join = parts => parts.filter(Boolean).join(' · ')
const unavailableText = n => n ? plural(n, 'reference with source unavailable', 'references with sources unavailable') : ''

/** Status headline/detail for a row; tone drives colour and the accent bar. */
export function describeCheck(summary, { batch = false } = {}) {
  const { status, totalRefs, processedRefs, verified, unverified, corrected } = summary
  const questions = summary.errors + summary.warnings
  const correctedText = corrected ? corrected + ' corrected by you' : ''
  const unavailable = summary.sourceUnavailable || 0
  const provisional = summary.provisional || 0
  const missing = Math.max(0, unverified - unavailable)
  const failed = batch && summary.documentsFailed ? plural(summary.documentsFailed, 'document', 'documents') + ' failed' : ''
  if (status === 'in_progress' || status === 'checking' || status === 'pending') {
    const headline = batch ? 'Checking, ' + summary.documentsDone + ' of ' + summary.documents
      : totalRefs > 0 ? 'Checking, ' + processedRefs + ' of ' + totalRefs : 'Finding references…'
    return { tone: 'progress', headline, detail: join([questions ? plural(questions, 'suggestion', 'suggestions') + ' so far' : '',
      failed, provisional ? plural(provisional, 'reference', 'references') + ' to check again' : '', unavailableText(unavailable - provisional)]) }
  }
  if (status === 'error') {
    return { tone: 'missing', headline: 'Check failed.', detail: batch ? failed : 'The document could not be checked.' }
  }
  const scope = batch ? (n) => 'in ' + n + ' of ' + summary.documents + ' documents' : () => ''
  if (status === 'cancelled') {
    return { tone: 'neutral', headline: 'Cancelled.', detail: totalRefs ? processedRefs + ' of ' + totalRefs + ' checked' : '' }
  }
  if (questions > 0) {
    return { tone: 'questions', headline: plural(questions, 'question', 'questions') + ' for you.',
      detail: join([scope(summary.documentsWithQuestions), failed, !batch && verified ? verified + ' verified' : '',
        missing ? missing + ' unverified' : '', unavailableText(unavailable), correctedText]) }
  }
  if (missing > 0) {
    return { tone: 'missing', headline: plural(missing, 'reference likely doesn’t exist.', 'references likely don’t exist.'),
      detail: join([scope(summary.documentsMissing), failed, verified ? verified + ' verified' : '',
        unavailableText(unavailable), correctedText]) }
  }
  if (unverified > 0) {
    // Every unverified reference is one whose source did not answer.
    return { tone: 'neutral', headline: plural(unverified, 'reference could not be checked.', 'references could not be checked.'),
      detail: join(['Source unavailable', failed, verified ? verified + ' verified' : '', correctedText]) }
  }
  if (!totalRefs) return { tone: 'neutral', headline: 'No references found.', detail: failed }
  if (failed) return { tone: 'missing', headline: failed + '.', detail: join([verified ? verified + ' verified' : '', correctedText]) }
  return { tone: 'good', headline: 'All good.', detail: join([batch ? plural(summary.documents, 'document', 'documents') : '', verified || !corrected ? verified + ' verified' : '', correctedText]) }
}

const DAY = 24 * 60 * 60 * 1000
/** "just now", "5 min ago", "3 h ago", "Yesterday", then "6 Dec" (with year when not this year). */
export function relativeTime(timestamp, now = Date.now()) {
  if (!timestamp) return ''
  const raw = String(timestamp)
  const time = Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(raw) || !raw.includes('T') && !raw.includes(' ') ? raw : raw.replace(' ', 'T') + 'Z')
  if (!Number.isFinite(time)) return ''
  const diff = Math.max(0, now - time)
  if (diff < 60 * 1000) return 'just now'
  if (diff < 60 * 60 * 1000) return Math.floor(diff / 60000) + ' min ago'
  const date = new Date(time)
  const today = new Date(now)
  if (diff < DAY && date.getDate() === today.getDate()) return Math.floor(diff / 3600000) + ' h ago'
  const yesterday = new Date(now - DAY)
  if (date.toDateString() === yesterday.toDateString()) return 'Yesterday'
  return date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(date.getFullYear() !== today.getFullYear() ? { year: 'numeric' } : {}) })
}
