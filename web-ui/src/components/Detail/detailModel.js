// Pure data shaping for the check-detail page (detail-spec §1–§16): one row per
// reference with its display status, entry text segments, banner copy and the
// counts the title bar, legend and share dialog show.
import {
  citedDocumentKindData, citedSnapshot, exportReferenceAsStyle, filterIssuesForStyle,
  formatDocumentKindDetail, hasUnresolvedIdentity,
} from '../../utils/formatters'
import { citedReferenceShell, hasActionableCorrection } from '../../utils/correctionUtils'
import { referenceLabel } from '../../utils/correctionFields'
import { referenceRowIdentity } from '../../utils/referenceIdentity'
import { getEffectiveReferenceStatus, getReviewList, isSourceUnavailableReference } from '../../utils/referenceStatus'
import { findingComparisonValues, formatFindingValue } from '../../utils/findingValues'
import { wordDiff } from '../../utils/wordDiff'

export const STATUS_ORDER = ['verified', 'corrected', 'warning', 'error', 'unverified', 'not-checked']

export const STATUS_LABEL = {
  verified: 'Verified', corrected: 'Corrected', warning: 'Warning', error: 'Error',
  unverified: 'Unverified', 'not-checked': 'Not checked yet', removed: 'Removed',
}

const NOT_CHECKED = new Set(['pending', 'checking', 'unchecked'])

/** Display status of one reference: the five card states plus "not checked". */
export function rowStatus(ref, { isComplete = false, decision = null } = {}) {
  const verdict = ref?.user_verdict?.status
  if (verdict === 'verified' || verdict === 'unverified') return verdict
  const status = getEffectiveReferenceStatus(ref, isComplete)
  if (NOT_CHECKED.has(status)) return 'not-checked'
  if (status === 'error') return 'error'
  if (status === 'unverified') return 'unverified'
  if (ref?._pre_correction || decision?.status === 'applied' || decision?.status === 'edited') return 'corrected'
  if (status === 'warning') return 'warning'
  return 'verified'
}

const styleFiltered = (ref, format) => {
  const errors = filterIssuesForStyle(ref.errors, ref, format)
  const warnings = filterIssuesForStyle(ref.warnings, ref, format)
  return errors === ref.errors && warnings === ref.warnings ? ref : { ...ref, errors, warnings }
}

export function citationUses(ref) {
  return ref?.citation_count || (Array.isArray(ref?.citation_contexts) ? ref.citation_contexts.length : 0)
    || (ref?.citation_context ? 1 : 0)
}

/** One row per reference in document order. */
export function buildDetailRows(references, { format = 'ieee', decisions = {}, isComplete = false, inProgress = false } = {}) {
  return (references || []).map((raw, position) => {
    if (!raw) return null
    const ref = styleFiltered(raw, format)
    const id = referenceRowIdentity(raw, position)
    const status = rowStatus(ref, { isComplete, decision: decisions[id] })
    return {
      id, position, ref, raw,
      label: referenceLabel(raw, position),
      status,
      // A source did not answer: the running check checks the reference again.
      provisional: inProgress && status === 'unverified' && isSourceUnavailableReference(ref),
      listId: getReviewList(raw),
      uses: citationUses(raw),
    }
  }).filter(Boolean)
}

export function countStatuses(rows) {
  const counts = Object.fromEntries(STATUS_ORDER.map(status => [status, 0]))
  for (const row of rows || []) counts[row.status] = (counts[row.status] || 0) + 1
  return counts
}

/** Rows shown in the paper for the active list tab and legend filter. */
export function matchesView(row, { listId = null, status = null } = {}) {
  if (listId && row.listId !== listId) return false
  if (status && row.status !== status) return false
  return true
}

/**
 * Paper entries in document order. When compacting the live view, entries
 * next to a flagged or selected reference stay visible, and longer verified
 * runs become gap rows. A single entry is shown instead of a gap.
 */
export function paperItems(rows, { selectedId = null, expandAll = false } = {}) {
  if (expandAll || rows.length <= 8) return rows.map(row => ({ type: 'entry', row }))
  const keep = rows.map(row => row.status !== 'verified' || row.id === selectedId)
  const near = rows.map((_, i) => keep[i] || keep[i - 1] || keep[i + 1] || i === 0 || i === rows.length - 1)
  const items = []
  let run = []
  const flush = () => {
    if (run.length === 1) items.push({ type: 'entry', row: run[0] })
    else if (run.length > 1) items.push({ type: 'gap', rows: run })
    run = []
  }
  rows.forEach((row, i) => {
    if (near[i]) { flush(); items.push({ type: 'entry', row }) } else run.push(row)
  })
  flush()
  return items
}

const safeStyle = (ref, format, index) => {
  try { return exportReferenceAsStyle(ref, format, index).trim() } catch { return '' }
}

export function citedText(ref, format, index) {
  return safeStyle(citedReferenceShell(ref), format, index) || ref?.raw_text || ref?.title || ''
}

export function suggestedText(ref, format, index) {
  return safeStyle(ref, format, index)
}

/**
 * Word diff reduced to one changed block: common leading and trailing words
 * stay plain, the middle becomes one deleted and one inserted run. Reads
 * better on citations than a word-level LCS, which interleaves fragments.
 */
export function blockDiff(before, after) {
  const ops = wordDiff(before, after)
  const first = ops.findIndex(op => op.type !== 'eq')
  if (first < 0) return ops
  let last = ops.length - 1
  while (ops[last].type === 'eq') last -= 1
  const middle = ops.slice(first, last + 1)
  const pick = type => middle.filter(op => op.type === 'eq' || op.type === type)
  return [...ops.slice(0, first), ...pick('del').map(op => ({ ...op, type: 'del' })),
    ...pick('add').map(op => ({ ...op, type: 'add' })), ...ops.slice(last + 1)]
}

const mergeOps = (ops, kindOf) => {
  const segments = []
  for (const op of ops) {
    const kind = kindOf(op.type)
    if (!kind) continue
    const last = segments[segments.length - 1]
    if (last && last.kind === kind) last.text += op.word + op.sep
    else segments.push({ kind, text: op.word + op.sep })
  }
  return segments
}

/**
 * Text segments of a paper entry: plain, "suggested" (wavy: what a pending
 * correction would change) or "del"/"ins" for a correction you applied.
 */
export function entrySegments(row, format) {
  const { ref, position, status } = row
  const cited = citedText(ref, format, position)
  if (status === 'corrected' && ref._pre_correction) {
    const before = citedText(ref._pre_correction, format, position)
    if (before && before !== cited) return mergeOps(blockDiff(before, cited), type => ({ eq: 'plain', del: 'del', add: 'ins' }[type]))
  }
  if ((status === 'warning' || status === 'error') && hasActionableCorrection(ref, format, position)) {
    const suggestion = suggestedText(ref, format, position)
    if (suggestion && suggestion !== cited) {
      return mergeOps(blockDiff(cited, suggestion), type => ({ eq: 'plain', del: 'suggested' }[type]))
    }
  }
  return [{ kind: 'plain', text: cited }]
}

const issueType = issue => String(issue?.error_type || issue?.warning_type || '').toLowerCase()

/** Errors (without the "unverified" marker) first, then warnings. */
export function displayIssues(ref) {
  const errors = (ref?.errors || []).filter(issue => issueType(issue) && issueType(issue) !== 'unverified')
  const warnings = (ref?.warnings || []).filter(issue => issueType(issue) || issue?.warning_details || issue?.error_details)
  return [...errors, ...warnings].map(issue => ({
    ...issue,
    type: issueType(issue),
    details: String(issue.error_details || issue.warning_details || '').trim(),
  }))
}

const HEADLINES = {
  author: 'Author list needs confirmation.',
  authors: 'Author list needs confirmation.',
  year: 'Year doesn’t match the published record.',
  venue: 'Venue doesn’t match the published record.',
  journal: 'Venue doesn’t match the published record.',
  title: 'Title doesn’t match the published record.',
  doi: 'DOI doesn’t match the published record.',
  url: 'Link doesn’t lead to the cited work.',
  arxiv_id: 'arXiv ID doesn’t match the published record.',
  pages: 'Pages don’t match the published record.',
  volume: 'Volume doesn’t match the published record.',
}

const FIELD_NAMES = { title: 'Title', authors: 'Author list', year: 'Year', venue: 'Venue name', doi: 'DOI', pages: 'Pages', volume: 'Volume', issue: 'Issue', url: 'Link' }

const sameValue = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null)

export function correctedFields(ref) {
  const before = ref?._pre_correction?.cited_metadata || ref?._pre_correction || {}
  const now = ref?.cited_metadata || ref || {}
  return Object.keys(FIELD_NAMES).filter(field => field in before && !sameValue(before[field], now[field]))
}

/** The user's own verdict after Keep original, as shown wherever the decision appears. */
export const VERDICT_LABEL = { verified: 'Verified by you', unverified: 'Marked unverified by you' }

/**
 * The user's verdict after Keep original, with the checker's own finding
 * (kept in user_verdict.original) so the original result stays visible.
 */
export function originalCheckerRow(ref) {
  const verdict = ref.user_verdict
  if (!verdict?.original) return null
  const original = {
    ...ref, status: undefined, errors: [], warnings: [], suggestions: [], corrected_reference: undefined,
    ...verdict.original, user_verdict: undefined,
  }
  return { ref: original, status: rowStatus(original, { isComplete: true }) }
}

function verdictBanner(ref) {
  const label = VERDICT_LABEL[ref.user_verdict?.status]
  if (!label) return null
  const strong = label + '.'
  const original = originalCheckerRow(ref)
  if (!original) return { strong, text: '' }
  const { status } = original
  const finding = bannerFor(original)
  return { strong, text: ' Checker result: ' + (STATUS_LABEL[status] || status) + ' — ' + finding.strong + finding.text }
}

// Opening of the backend's finding about a cited page it left alone during a rate limit.
const PAGE_NOT_REQUESTED = 'The cited page was not requested while '

/** The stored reason why the cited page could not be read or was not requested; '' for any other finding. */
function citedPageReason(ref, unavailable) {
  const issue = (ref.errors || []).find(item => unavailable
    ? String(item?.error_details || '').startsWith(PAGE_NOT_REQUESTED)
    : item?.verification_reason === 'url_access_failed')
  return String(issue?.error_details || '').trim()
}

const LINK_RESPONDS = 'The cited link responds.'
const DIRECT_SOURCES = {
  'web page': LINK_RESPONDS, website: LINK_RESPONDS, 'pdf document': LINK_RESPONDS,
  github: 'Found on GitHub.', 'github file': 'Found on GitHub.',
}

/**
 * What a match at the cited address showed; null for a database match. There
 * is no published record behind it: the checker compares a page only roughly,
 * does not read a PDF and accepts a page that blocks reading (HTTP 403).
 */
export function directSourceFinding(ref) {
  const source = ref.matched_database || (ref.verified_via_website ? 'Web page' : '')
  const strong = DIRECT_SOURCES[source.trim().toLowerCase()]
  return strong ? { strong, text: ' Title, authors, year and venue were not confirmed against a published record.' } : null
}

/**
 * The cited fields a database match confirmed; a field the citation lacks was
 * not compared. Results saved before `agreed_fields` existed list every cited field.
 */
function agreementText(ref) {
  const cited = citedSnapshot(ref)
  const authorsCited = !cited.url_reference && cited.authors?.length > 0
  const authorsOpen = authorsCited
    && [ref.author_list_diff, ref.contributor_assessment].some(assessment => assessment?.status === 'uncertain')
  const agreed = field => !Array.isArray(ref.agreed_fields) || ref.agreed_fields.includes(field)
  const fields = [
    !cited.url_reference && cited.title && 'title',
    authorsCited && !authorsOpen && 'authors',
    cited.year && 'year',
    (cited.venue || cited.journal || cited.booktitle) && 'venue',
  ].filter(field => field && agreed(field))
  const list = fields.length > 1 ? fields.slice(0, -1).join(', ') + ' and ' + fields[fields.length - 1] : fields[0]
  const verb = fields.length > 1 || fields[0] === 'authors' ? ' agree.' : ' agrees.'
  return (list ? ' ' + list[0].toUpperCase() + list.slice(1) + verb : '')
    + (authorsOpen ? ' The author list could not be confirmed.' : '')
}

/** Banner copy (§8): a SemiBold sentence and an optional regular sentence. */
export function bannerFor(row) {
  const { status, ref } = row
  const verdict = verdictBanner(ref)
  if (verdict) return verdict
  if (status === 'verified') {
    const direct = directSourceFinding(ref)
    const strong = direct?.strong || 'Matches the published record.'
    const suggestion = (ref.suggestions || [])[0]
    if (suggestion) return { strong, text: (direct?.text || '') + ' ' + (suggestion.suggestion_details || suggestion.message || suggestion.error_details || 'A formatting suggestion is available.') }
    return { strong, text: direct?.text || agreementText(ref) }
  }
  if (status === 'unverified' && isSourceUnavailableReference(ref)) {
    const reason = citedPageReason(ref, true)
    return { strong: 'Source unavailable.', text: row.provisional
      ? ' ' + (reason || 'A source did not answer').replace(/\.$/, '') + '. This reference is checked again before the check ends.'
      : ' ' + (reason || 'A source did not answer, so this reference could not be checked.') }
  }
  if (status === 'unverified') {
    return { strong: 'Could not verify.', text: ' ' + (citedPageReason(ref, false) || 'The paper was not found in any of the searched databases.') }
  }
  if (status === 'not-checked') return { strong: 'Not checked yet.', text: ' This reference is still waiting for its check.' }
  if (status === 'corrected') {
    const fields = correctedFields(ref).map(field => FIELD_NAMES[field])
    const list = fields.length > 1
      ? fields.slice(0, -1).join(', ') + ' and ' + fields[fields.length - 1].toLowerCase()
      : fields[0]
    return { strong: 'Corrected by you.', text: list ? ' ' + list + ' set to the published ' + (fields.length > 1 ? 'ones.' : 'one.') : '' }
  }
  const issue = displayIssues(ref)[0]
  const strong = ref.candidate_identity_assessment?.possible_other_work ? 'The match may be a different work.' : HEADLINES[issue?.type] || (status === 'error' ? 'Doesn’t match the published record.' : 'Needs your review.')
  return {
    strong: directSourceFinding(ref) ? strong.replace('the published record', 'the cited source') : strong,
    text: issue?.details ? ' ' + issue.details : '',
  }
}

const lastName = name => String(name || '').trim().split(/\s+/).pop()?.replace(/[^\p{L}\p{N}-]/gu, '').toLowerCase()

/** Split a cited author list into kept and removed names against the record. */
export function authorDiff(cited, actual) {
  const actualNames = new Set(String(actual || '').split(/;|\band\b/u).map(lastName).filter(Boolean))
  const names = String(cited || '').split(';').map(name => name.trim()).filter(Boolean)
  if (names.length < 2 || !actualNames.size) return null
  const kept = names.filter(name => actualNames.has(lastName(name)))
  const removed = names.filter(name => !actualNames.has(lastName(name)))
  return removed.length && kept.length ? { kept, removed } : null
}

const showValue = value => Array.isArray(value) ? value.join('; ') : String(value ?? '')

const authorList = value => String(value || '').split(';').map(name => name.trim()).filter(Boolean)
const verifiedAuthorList = issue => {
  const structured = [issue.author_list_diff?.actual_authors, issue.actual_value].find(Array.isArray)
  if (structured) return structured.map(formatFindingValue).filter(Boolean)
  return typeof issue.actual_value === 'string' && issue.actual_value.includes(';') ? authorList(issue.actual_value) : []
}
const TRUNCATED_AUTHORS = /\bet\s*al\b|\bothers\b|…|\.\.\./i

/**
 * Verified author list to offer when the only finding is an author deviation
 * (V7). Apply stays off for such rows because an author-list mismatch is
 * never corrected automatically; the user may still take over a complete
 * verified list explicitly. Null when other fields differ, the list is
 * truncated or empty, or the matched work's identity is unresolved.
 */
export function verifiedAuthorsOffer(row) {
  const { status, ref } = row || {}
  if ((status !== 'warning' && status !== 'error') || !ref || hasUnresolvedIdentity(ref)) return null
  const issues = displayIssues(ref)
  if (!issues.length || !issues.every(issue => issue.type === 'author' || issue.type === 'authors')) return null
  if (issues.some(issue => issue.metadata_classification === 'author_list_unverified')) return null
  const issue = issues.find(item => verifiedAuthorList(item).length)
  if (!issue) return null
  const names = verifiedAuthorList(issue)
  if (!names.length || names.some(name => TRUNCATED_AUTHORS.test(name))) return null
  return names.join('; ') === authorList(findingComparisonValues(issue).cited).join('; ') ? null : names
}

/** Cited/Actual (or Before/Now) rows of the card (§7, §8). */
export function comparisonFor(row) {
  const { status, ref } = row
  if (status === 'corrected') {
    if (!ref._pre_correction) return null
    const before = ref._pre_correction.cited_metadata || ref._pre_correction
    const now = ref.cited_metadata || ref
    const field = correctedFields(ref)[0]
    return field ? { labels: ['Before', 'Now'], cited: showValue(before[field]), actual: showValue(now[field]), strike: true } : null
  }
  if (status === 'unverified') {
    const snapshot = citedSnapshot(ref)
    const venue = String(snapshot.venue || snapshot.journal || '').trim()
    const publication = venue && venue !== '0' ? venue : formatDocumentKindDetail(citedDocumentKindData(ref))
    const cited = [publication, snapshot.year].filter(Boolean).join(' · ')
    const link = snapshot.cited_url || (snapshot !== ref && snapshot.url) || null
    return cited || link ? { labels: ['Cited'], cited, link } : null
  }
  if (status !== 'warning' && status !== 'error') return null
  const issue = displayIssues(ref).find(item => {
    const values = findingComparisonValues(item)
    return values.cited || values.actual
  })
  if (!issue) return null
  const { cited, actual } = findingComparisonValues(issue)
  const authors = issue.type.startsWith('author') ? authorDiff(cited, actual) : null
  return { labels: ['Cited', 'Actual'], cited, actual, authors }
}

/** Meta line counts for the title bar (§1). */
export function metaParts(counts) {
  return [
    ['verified', counts.verified, 'verified'],
    ['corrected', counts.corrected, 'corrected'],
    ['warning', counts.warning, counts.warning === 1 ? 'warning' : 'warnings'],
    ['error', counts.error, counts.error === 1 ? 'error' : 'errors'],
    ['unverified', counts.unverified, 'unverified'],
  ].filter(([, n]) => n > 0)
}

export const needsAttention = row => ['warning', 'error', 'unverified'].includes(row.status)

/** Deep-search block state (§9) from the reference's search operation. */
export function deepSearchState(operation) {
  if (!operation || operation.operation_type !== 'search-all') return null
  const sources = Object.values(operation.sources || {})
  const total = Math.max(sources.length, (operation.configured_sources || []).length)
  const done = sources.filter(source => !['queued', 'running', 'waiting'].includes(source?.status)).length
  if (['queued', 'running', 'cancelling'].includes(operation.status)) {
    return { kind: 'running', total, done, cancelling: operation.status === 'cancelling' }
  }
  if (operation.status !== 'completed') {
    return { kind: 'stopped', total, message: operation.error_message || 'The search stopped before it finished.' }
  }
  const found = operation.reference
  const better = found && ['verified', 'website_verified', 'suggestion'].includes(getEffectiveReferenceStatus(found, true))
  return better ? { kind: 'better', total, reference: found } : { kind: 'none', total }
}

/** Database the reference was matched in (§7 "Match source"). */
export function matchSource(ref) {
  if (ref.from_fuzzy_cache) return 'Cache'
  return ref.matched_database || ref.enrichment?.source_label || null
}

/** Citing passages of a reference, structured or legacy. */
export function citingPassages(ref) {
  const structured = Array.isArray(ref.citation_contexts) ? ref.citation_contexts : []
  const list = structured.length ? structured : (ref.citation_context ? [{ sentence: ref.citation_context }] : [])
  return list.map(ctx => (typeof ctx === 'string' ? { sentence: ctx } : ctx)).filter(ctx => (ctx?.sentence || ctx?.text || '').trim())
}


/**
 * Start-phase text for a running check before any reference exists, taken
 * from the live backend status ("Extracting text from file...", "Extracting
 * references via LLM (chunk 2/5)..."). Generic start messages and empty input
 * return null so the caller keeps its default wording.
 */
export function startPhaseText(message) {
  const text = (message || '').trim()
  if (!text || /^(check started|starting check|reconnected)/i.test(text)) return null
  return text.replace(/\.\.\.$/, '…')
}

/** Body excerpt: contexts shown before "Show more"; a new reference starts at this budget again. */
export const INITIAL_CONTEXTS = 4

const hasCitingPassages = row => citingPassages(row.ref).length > 0

/**
 * The reference whose in-text citations the body excerpt shows: the selected
 * entry of the current view, otherwise the first entry of the view. When that
 * first entry was never located in the text, the first entry that was is shown
 * instead, so the excerpt is not empty while other entries have citations.
 * While a check runs, `preferredId` (the margin-note reference) is the default
 * before that rule, as long as it is in the view and was located in the text.
 * Removed references are not part of `rows` and can never become the default.
 */
export function contextReference(rows, selectedId, view, preferredId = null) {
  const visible = rows.filter(row => matchesView(row, view))
  const selected = visible.find(row => row.id === selectedId)
  if (selected) return selected
  const preferred = preferredId != null && visible.find(row => row.id === preferredId)
  if (preferred && hasCitingPassages(preferred)) return preferred
  if (!visible.length || hasCitingPassages(visible[0])) return visible[0] || null
  return visible.find(hasCitingPassages) || null
}

/**
 * Row-like view of a removed reference for the body excerpt. It has no status
 * of its own, so it never matches a view and never becomes a default; it is
 * shown only when chosen in the "Removed references" disclosure.
 */
export function removedContextRow(snapshot, label) {
  return { id: 'removed:' + snapshot._stashKey, status: 'removed', removed: true, label, ref: snapshot }
}

/** Only mark text that actually occurs in the extracted context. */
export function contextMarker(row, context) {
  const marker = context.marker || (row.label.sourceNumber != null ? row.label.entry : '')
  return marker && (context.sentence || context.text).includes(marker) ? marker : ''
}

const refsList = rows => rows.slice(0, 6).map(row => row.label.entry).join(', ') + (rows.length > 6 ? ' and ' + (rows.length - 6) + ' more' : '')

/** Bullet points of "Summary of this check", written from the results. */
export function checkSummaryLines(rows, counts) {
  const lines = [rows.length + ' references, ' + counts.verified + ' verified.']
  const attention = rows.filter(row => row.status === 'warning' || row.status === 'error')
  if (attention.length) lines.push(attention.length + (attention.length === 1 ? ' needs' : ' need') + ' your decision: ' + refsList(attention) + '.')
  const corrected = rows.filter(row => row.status === 'corrected')
  if (corrected.length) lines.push(corrected.length + (corrected.length === 1 ? ' was' : ' were') + ' corrected by you: ' + refsList(corrected) + '.')
  const unverified = rows.filter(row => row.status === 'unverified')
  lines.push(unverified.length ? unverified.length + ' could not be verified: ' + refsList(unverified) + '.' : 'No unverifiable references.')
  return lines
}
