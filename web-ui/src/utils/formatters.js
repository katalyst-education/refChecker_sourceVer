import { shouldSuppressVenueWarning, venuesCoreMatch } from './venueAbbreviations'
import { getEffectiveReferenceStatus, isSourceUnavailableReference, SOURCE_UNAVAILABLE_MESSAGE } from './referenceStatus'

/**
 * Pick the singular or plural form of a noun for a count.
 *
 * Exists because counts and their nouns were being concatenated by hand all
 * over the UI, which reads fine at 2+ and wrong at exactly 1 ("1 Suggestions",
 * "1 refs", "1 errors"). Defaults to the regular English `-s` plural; pass an
 * explicit plural for irregulars.
 *
 * @param {number} count
 * @param {string} singular - e.g. 'reference'
 * @param {string} [plural] - defaults to `${singular}s`
 * @returns {string} the correct noun form ALONE (does not include the number)
 */
export function plural(count, singular, plural_) {
  return Number(count) === 1 ? singular : (plural_ ?? `${singular}s`)
}

/**
 * "1 reference" / "3 references" — the count and its correctly-formed noun.
 * Numbers are locale-formatted so large counts read "1,234 references".
 *
 * @param {number} count
 * @param {string} singular
 * @param {string} [plural_] - defaults to `${singular}s`
 * @returns {string}
 */
export function countLabel(count, singular, plural_) {
  const n = Number(count) || 0
  return `${n.toLocaleString('en-US')} ${plural(n, singular, plural_)}`
}


/**
 * Format a date for display
 * @param {string|Date} date - Date to format
 * @returns {string} Formatted date string
 */
export function formatDate(date) {
  // Backend stores UTC timestamps without a timezone suffix (e.g. "2026-02-01 23:03:05").
  // Append 'Z' so the browser interprets them as UTC and displays in local time.
  let input = date
  if (typeof input === 'string' && !input.endsWith('Z') && !input.includes('+') && !input.includes('T')) {
    input = input.replace(' ', 'T') + 'Z'
  }
  const d = new Date(input)
  const now = new Date()
  // "Today" and "Yesterday" are calendar labels, not elapsed-time
  // buckets.  Comparing `now - d` made (for example) yesterday at 16:00
  // appear as Today until 16:00 the following day.  Normalize both values
  // to local midnight; rounding also keeps the calculation stable across
  // 23/25-hour daylight-saving transitions.
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const dateDay = new Date(d.getFullYear(), d.getMonth(), d.getDate())
  const diffDays = Math.round((today - dateDay) / (1000 * 60 * 60 * 24))
  
  if (diffDays === 0) {
    return `Today at ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
  } else if (diffDays === 1) {
    return `Yesterday at ${d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`
  } else if (diffDays > 1 && diffDays < 7) {
    return d.toLocaleDateString([], { weekday: 'long', hour: '2-digit', minute: '2-digit' })
  } else {
    return d.toLocaleDateString([], { 
      year: 'numeric', 
      month: 'short', 
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit'
    })
  }
}

/**
 * Format authors for display
 * @param {string[]} authors - Array of author names
 * @returns {string} Formatted author string
 */
/**
 * Coerce an author entry of unknown shape into a display string.
 * Backends return a mix of bare strings ("Smith, J."), dicts
 * ({name: "..."}), and OpenAlex-style nested dicts ({author: {display_name}}).
 * Without this, .join(', ') on dict entries produces "[object Object]".
 */
function _authorToString(a) {
  if (a == null) return ''
  if (typeof a === 'string') return decodeReferenceText(a)
  if (typeof a !== 'object') return String(a)
  if (typeof a.literal === 'string') return decodeReferenceText(a.literal)
  if (typeof a.name === 'string') return decodeReferenceText(a.name)
  if (typeof a.full_name === 'string') return decodeReferenceText(a.full_name)
  if (typeof a.display_name === 'string') return decodeReferenceText(a.display_name)
  if (a.author && typeof a.author === 'object') {
    if (typeof a.author.display_name === 'string') return decodeReferenceText(a.author.display_name)
    if (typeof a.author.name === 'string') return decodeReferenceText(a.author.name)
  }
  // Family + given (CSL JSON style)
  if (a.family || a.given || a.familyName || a.givenName) {
    return [a.given || a.givenName, a.family || a.familyName].filter(Boolean).map(decodeReferenceText).join(' ')
  }
  return ''
}

export function isCorporateAuthor(author) {
  if (author && typeof author === 'object') {
    const kind = String(author.kind || author.nameType || author.type || '').toLowerCase()
    if (['organization', 'organisation', 'corporate', 'corporatebody'].includes(kind) || author.literal) return true
    if (kind === 'person') return false
  }
  const name = _authorToString(author).trim()
  if (/\b(?:institute|institution|university|agency|committee|consortium|collaboration|corporation|organization|organisation|department|centre|center|association|foundation|society|council|laborator(?:y|ies)|bureau|office|team|group)\b/i.test(name)) return true
  return name.split(/\s+(?:and|&)\s+/i).every(part => /^[\p{Lu}\p{N}-]{2,}$/u.test(part))
}

// Metadata APIs occasionally return HTML character references in otherwise
// plain-text fields. Citation previews render text nodes, so decode the small,
// safe entity subset here rather than exposing strings such as "&#x32;022".
function decodeReferenceText(value) {
  if (typeof value !== 'string' || !value.includes('&')) return value
  const named = { amp: '&', apos: "'", gt: '>', lt: '<', nbsp: ' ', quot: '"' }
  return value
    .replace(/&#(x[0-9a-f]+|\d+);/gi, (entity, raw) => {
      const codePoint = raw[0].toLowerCase() === 'x'
        ? Number.parseInt(raw.slice(1), 16)
        : Number.parseInt(raw, 10)
      try {
        return Number.isInteger(codePoint) && codePoint >= 0 && codePoint <= 0x10ffff
          ? String.fromCodePoint(codePoint)
          : entity
      } catch {
        return entity
      }
    })
    .replace(/&(amp|apos|gt|lt|nbsp|quot);/gi, (entity, name) => named[name.toLowerCase()] || entity)
}

// R09/R41: a bare "et al."/"and others" token is a TRUNCATION SENTINEL, not
// a person. Extractors sometimes emit it as a standalone author entry, which
// otherwise renders as a fake chip with a trailing comma. Strip it from the
// display list so only real names render; the "et al." UI affordance is driven
// separately (see `hasEtAlSentinel` + the AuthorsLine expand control).
export function isEtAlSentinel(value) {
  const t = String(value || '')
    .normalize('NFKC')
    .trim()
    .replace(/[.,;]+$/, '')
    .trim()
    .toLowerCase()
  return /^et(?:\.\s*|\s+)al$/.test(t) || t === 'and others' || t === 'others'
}

const attachedEtAl = /\s+et(?:\.\s*|\s+)al\.?$/i

function displayAuthorName(name) {
  return !name || isEtAlSentinel(name) ? '' : name.trim().replace(attachedEtAl, '')
}

export function normalizeAuthors(authors) {
  if (!authors) return []
  if (typeof authors === 'string') {
    // Sometimes backend returns a JSON-string of an array
    if (authors.startsWith('[')) {
      try {
        const parsed = JSON.parse(authors)
        if (Array.isArray(parsed)) return normalizeAuthors(parsed)
      } catch { /* fall through to comma split */ }
    }
    if (isCorporateAuthor(authors)) return [displayAuthorName(decodeReferenceText(authors))].filter(Boolean)
    return authors.split(/,\s*|\s+and\s+/i).map(displayAuthorName).filter(Boolean)
  }
  if (!Array.isArray(authors)) return []
  return authors.map(_authorToString).map(displayAuthorName).filter(Boolean)
}

// R09: true when the raw author payload ends with an "et al."/"and others"
// truncation sentinel — signalling the list is incomplete and the UI should
// offer to expand to the full enriched author list when one is available.
export function hasEtAlSentinel(authors) {
  if (!authors) return false
  let raw
  if (typeof authors === 'string') {
    if (authors.startsWith('[')) {
      try {
        const parsed = JSON.parse(authors)
        raw = Array.isArray(parsed) ? parsed.map(_authorToString) : [authors]
      } catch { raw = authors.split(/,\s*|\s+and\s+/i) }
    } else {
      raw = authors.split(/,\s*|\s+and\s+/i)
    }
  } else if (Array.isArray(authors)) {
    raw = authors.map(_authorToString)
  } else {
    return false
  }
  return raw.some(s => isEtAlSentinel(s) || attachedEtAl.test(String(s || '').trim()))
}

const withEtAl = (names, incomplete) => (incomplete && names.length ? [...names, 'et al.'] : names)

// An initial, "Jr.", "Inc." or "et al." already ends the author list with its period.
const endWithPeriod = authors => (authors.endsWith('.') ? authors : `${authors}.`)

export function formatAuthors(authors, truncate = false) {
  const list = normalizeAuthors(authors)
  const incomplete = hasEtAlSentinel(authors)
  if (list.length === 0) return incomplete ? 'et al.' : 'Unknown authors'
  if (truncate && list.length > 2) {
    return `${list[0]} et al.`
  }
  if (incomplete || list.length > 10) {
    const separator = list.length === 1 ? ' ' : ', '
    return list.slice(0, 10).join(', ') + separator + 'et al.'
  }
  if (list.length === 1) return list[0]
  if (list.length === 2) return `${list[0]} and ${list[1]}`
  return list.join(', ')
}

export function isNoDatePlaceholder(value) {
  if (value === null || value === undefined) return false
  const text = String(value).trim().toLowerCase()
  if (!text) return false
  const compact = text.replace(/\s+/g, '')
  return ['n.d.', 'n.d', 'nd'].includes(compact) || ['no date', 'undated'].includes(text)
}

export function displayReferenceValue(value) {
  return isNoDatePlaceholder(value) ? '' : value
}

/**
 * Format a reference in standard bibliographic format
 * @param {object} ref - Reference object
 * @returns {string} Formatted reference
 */
export function formatReference(ref) {
  const parts = []
  
  if (ref.authors?.length > 0) {
    parts.push(formatAuthors(ref.authors))
  }
  
  const year = displayReferenceValue(ref.year)
  if (year) {
    parts.push(`(${year})`)
  }
  
  if (ref.title) {
    parts.push(`"${ref.title}"`)
  }
  
  const venue = displayReferenceValue(ref.venue)
  if (venue) {
    parts.push(venue)
  }
  
  return parts.join(' ')
}

/**
 * Truncate text with ellipsis
 * @param {string} text - Text to truncate
 * @param {number} maxLength - Maximum length
 * @returns {string} Truncated text
 */
export function truncate(text, maxLength = 50) {
  if (!text || text.length <= maxLength) return text
  return text.slice(0, maxLength - 3) + '...'
}

/**
 * Format file size
 * @param {number} bytes - Size in bytes
 * @returns {string} Formatted size string
 */
export function formatFileSize(bytes) {
  if (bytes === 0) return '0 Bytes'
  const k = 1024
  const sizes = ['Bytes', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

/**
 * Get status color class based on status
 * @param {string} status - Status string (verified, error, warning, unverified)
 * @returns {object} Object with text and bg color classes
 */
export function getStatusColors(status) {
  switch (status?.toLowerCase()) {
    case 'verified':
      return { text: 'var(--color-success)', bg: 'var(--color-success-bg)' }
    case 'error':
      return { text: 'var(--color-error)', bg: 'var(--color-error-bg)' }
    case 'warning':
      return { text: 'var(--color-warning)', bg: 'var(--color-warning-bg)' }
    case 'unverified':
    default:
      return { text: 'var(--color-text-muted)', bg: 'var(--color-bg-tertiary)' }
  }
}

/**
 * Parse error/warning details to extract cited/actual values
 * Handles formats like:
 * - "Title mismatch:\n       cited:  value\n       actual: value"
 * - "Venue mismatch: cited: value actual: value"
 * @param {string} details - Error details string
 * @returns {object|null} Parsed object with prefix, cited, actual or null if not parseable
 */
function parseErrorDetailsForMarkdown(details) {
  if (!details) return null
  
  // Try multiline format first: "Prefix:\n       cited:  value\n       actual: value"
  const lines = details.split('\n')
  if (lines.length >= 3) {
    const prefix = lines[0].replace(/:$/, '').trim()
    const citedMatch = lines[1].match(/cited:\s*(.*)/)
    const actualMatch = lines[2].match(/actual:\s*(.*)/)
    if (citedMatch || actualMatch) {
      return {
        prefix,
        cited: citedMatch ? citedMatch[1].trim() : null,
        actual: actualMatch ? actualMatch[1].trim() : null
      }
    }
  }
  
  // Try single-line format: "Prefix: cited: value actual: value" or "Prefix cited: value actual: value"
  const singleLineMatch = details.match(/^(.+?):?\s*cited:\s*([^a]+?)(?:\s+actual:\s*(.+))?$/i)
  if (singleLineMatch) {
    return {
      prefix: singleLineMatch[1].trim(),
      cited: singleLineMatch[2]?.trim() || null,
      actual: singleLineMatch[3]?.trim() || null
    }
  }
  
  // Try format with "cited:" and "actual:" anywhere in string
  const citedIdx = details.toLowerCase().indexOf('cited:')
  const actualIdx = details.toLowerCase().indexOf('actual:')
  if (citedIdx !== -1 && actualIdx !== -1 && actualIdx > citedIdx) {
    const prefix = details.substring(0, citedIdx).replace(/:$/, '').trim()
    const cited = details.substring(citedIdx + 6, actualIdx).trim()
    const actual = details.substring(actualIdx + 7).trim()
    return { prefix, cited, actual }
  }
  
  return null
}

/**
 * Extract corrected reference data from errors and warnings
 * Uses 'actual' values from mismatches when available
 * @param {object} ref - Reference object with errors/warnings
 * @returns {object} Corrected reference data
 */
/**
 * Render a single error/warning/suggestion object as a human string.
 *
 * Backend ships issues as `{error_type, error_details, actual_value, ...}`
 * objects. Naive `e.message || String(e)` falls through to `String(obj)`
 * which produces "[object Object]". Walk the known fields in priority
 * order; fall back to a safely stringified JSON last so we never render
 * literal `[object Object]`.
 */
export function formatIssueLine(issue) {
  if (!issue) return ''
  if (typeof issue === 'string') return issue
  if (typeof issue !== 'object') return String(issue)
  if (issue.message) return String(issue.message)
  if (issue.error_details) return String(issue.error_details)
  if (issue.detail) return String(issue.detail)
  if (issue.text) return String(issue.text)
  if (issue.error_type) {
    const t = String(issue.error_type)
    if (issue.actual_value !== undefined && issue.cited !== undefined) {
      return `${t}: cited '${issue.cited}', actual '${issue.actual_value}'`
    }
    if (issue.actual_value !== undefined) return `${t} → ${issue.actual_value}`
    return t
  }
  try { return JSON.stringify(issue) } catch { return '(unrenderable issue)' }
}

/**
 * True if a citation that lists ``citedCount`` authors in a style with
 * the supplied et-al rules is conforming to that style — and therefore
 * the author-list "mismatch" the verifier reported against a longer
 * actual list is not a real correction the user needs to act on.
 *
 * Example: cited reference lists 1 author with "et al.", actual paper
 * has 4 authors, style = MLA (max_authors=1, et_al_threshold=3). The
 * cited form is exactly what MLA prescribes, so we suppress the
 * "Author count mismatch" issue from the Corrections panel.
 */
export function isAuthorCountConsistentWithStyle(citedCount, actualCount, style) {
  const defaults = CITATION_STYLE_DEFAULTS[style]
  if (!defaults) return false
  const threshold = defaults.et_al_threshold
  const cap = defaults.max_authors
  // Styles without an et-al rule (bibtex, plaintext) keep the full
  // author list, so any count mismatch IS a real correction.
  if (threshold == null || cap == null) return false
  return Number(actualCount) >= threshold && Number(citedCount) <= cap
}

// ────────────────────────────────────────────────────────────────────
// Cosmetic-difference detection
//
// Verifiers raise a mismatch whenever the cited string doesn't byte-
// match the canonical DB record, but the vast majority of "mismatches"
// users see are just style differences: ISO 4 venue abbreviations,
// page-range dashes, DOI URL prefixes, sentence-case vs title-case
// titles, "Lastname F" vs "F. Lastname", year-in-parentheses, et al.
// truncation. These helpers normalise per error type and answer "are
// these two strings the same thing under that style's rules?" — when
// yes, the issue is suppressed from the corrections panel.
//
// New error-types added here should follow the same shape:
//   case '<type>': return normalize(cited) === normalize(actual)
// keeping the comparison conservative (false positives are worse than
// false negatives — we'd rather surface a real correction than hide
// it).
// ────────────────────────────────────────────────────────────────────

const _COSMETIC_STOPWORDS = new Set([
  'the', 'a', 'an', 'of', 'on', 'in', 'at', 'to', 'for', 'with',
  'by', 'and', 'or', 'but', 'as', 'from',
])

const _foldText = (s) =>
  String(s || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')   // strip combining diacritics
    .toLowerCase()

const _normalizeTitle = (s) =>
  _foldText(s)
    .replace(/\\[a-z]+\s*\{([^}]*)\}/gi, '$1')   // strip simple LaTeX commands
    .replace(/[^a-z0-9 ]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()

const _normalizeYear = (s) => {
  const m = String(s ?? '').match(/\b(?:19|20)\d{2}\b/)
  return m ? m[0] : null
}

const _normalizePages = (s) => {
  const nums = String(s ?? '').match(/\d+/g) || []
  if (nums.length === 0) return ''
  return nums.slice(0, 2).map(n => parseInt(n, 10)).join('-')
}

const _normalizeDoi = (s) =>
  _foldText(s)
    .replace(/^https?:\/\/(?:dx\.)?doi\.org\//, '')
    .replace(/^doi:\s*/, '')
    .trim()

const _venueTokens = (s) =>
  _foldText(s)
    .replace(/\([^)]*\)/g, '')        // drop catalog parentheticals
    .replace(/[^a-z0-9 ]+/g, ' ')
    .split(/\s+/)
    .filter(w => w.length >= 2 && !_COSMETIC_STOPWORDS.has(w))

const _venuesEquivalent = (cited, actual) => {
  // Style-independent core match (':' subtitle, NLM word abbreviations,
  // Part-A designators, '&' connectors, foreign-language abbreviations).
  if (venuesCoreMatch(cited, actual)) return true
  const c = _venueTokens(cited)
  const a = _venueTokens(actual)
  if (c.length === 0 || a.length === 0) return false
  if (c.join(' ') === a.join(' ')) return true
  // ISO 4 acceptance: every cited token must be a 3+-char prefix of
  // some actual token (or vice versa for the reverse abbreviation).
  // "Clin Anat" → "Clinical Anatomy"; "J Bone Joint Surg" → "Journal
  // of Bone and Joint Surgery".
  return c.every(cw =>
    a.some(aw =>
      cw.length >= 3 && aw.length >= 3 &&
      (aw.startsWith(cw) || cw.startsWith(aw))
    )
  )
}

// True when a token looks like initials rather than a surname /
// given name. We use the ORIGINAL case (not the folded lowercase)
// because uppercase is the strongest signal that a 2-letter token
// like "PM" is initials, while a mixed-case token like "Wu" is a
// surname. A token is "initial-like" when:
//   - every hyphen segment is a single letter ("p-m"), OR
//   - it's at most 4 letters and entirely uppercase ("PM", "ABC"),
//     OR length 1 (any case).
const _looksLikeInitials = (token) => {
  if (!token) return false
  if (token.length === 1) return /[A-Za-zÀ-ÿ]/.test(token)
  if (token.includes('-')) {
    return token.split('-').every(seg => seg.length === 1 && /[A-Za-zÀ-ÿ]/.test(seg))
  }
  return token.length <= 4 && token === token.toUpperCase() && /^[A-ZÀ-Ý]+$/.test(token)
}

const _surnameCandidates = (raw) => {
  // Returns the candidate surname strings for a name, in lowercase.
  // Most names give a single answer; ambiguous 2-token names with no
  // initials (e.g. "Wu Yifeng" — could be Chinese surname-first or
  // Western given-first) give two candidates and we let the matcher
  // resolve which is right by intersecting with the other name's
  // candidates.
  const cleaned = String(raw || '')
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/\./g, '')
  const parts = cleaned.split(/[\s,]+/).filter(Boolean)
  if (parts.length === 0) return []
  const nonInitials = parts.filter(p => !_looksLikeInitials(p))
  if (nonInitials.length === 0) return [parts[0].toLowerCase()]
  if (nonInitials.length === 1) return [nonInitials[0].toLowerCase()]
  // 2+ non-initial tokens: ambiguous. Report both first and last as
  // possible surnames so "Wu Yifeng" matches "Wu Y" via "wu" AND
  // "Yifeng Wu" matches the same via "wu".
  const first = nonInitials[0].toLowerCase()
  const last = nonInitials[nonInitials.length - 1].toLowerCase()
  if (first === last) return [first]
  return [last, first]
}

const _authorSurname = (s) => {
  // Single-surname accessor for legacy callers. Returns the
  // "preferred" candidate (the last non-initial token, Western
  // convention — Dutch tussenvoegsel still works because "berg" is
  // the last non-initial in "van der berg").
  const c = _surnameCandidates(s)
  return c[0] || ''
}

// Per-author signature SET: emit one signature per plausible surname
// interpretation. "Wu Yifeng" (Chinese surname-first OR Western
// given-first) emits both "wu|y" and "yifeng|w" so a match against
// either "Wu Y" or "Yifeng Wu" succeeds.
const _authorSignatureSet = (raw) => {
  const surnames = _surnameCandidates(raw)
  if (surnames.length === 0) return []
  const parts = _foldText(raw)
    .replace(/\./g, '')
    .split(/[\s,]+/)
    .filter(Boolean)
  const sigs = []
  for (const surname of surnames) {
    const oneChar = parts.find(p => p.length === 1 && p !== surname)
    let initial = oneChar || ''
    if (!initial) {
      const leading = parts.find(p => p !== surname)
      if (leading) initial = leading[0]
    }
    sigs.push(initial ? `${surname}|${initial}` : surname)
  }
  return sigs
}

const _authorListSignatureSets = (s) => {
  if (s == null) return []
  const text = Array.isArray(s) ? s.join('; ') : String(s)
  return text
    .split(/[;,]\s*|\s+and\s+/i)
    .map(_authorSignatureSet)
    .filter(sigs => sigs.length > 0)
}

// True iff at least one signature in `sigs` matches at least one
// signature in any entry of `listOfSigSets`. Bare-surname tolerance:
// "smith" matches "smith|j" too — a citation lacking initials still
// resolves against a fully-named DB record.
const _signatureSetMatchesAny = (sigs, listOfSigSets) => {
  for (const other of listOfSigSets) {
    for (const o of other) {
      if (sigs.includes(o)) return true
      const [otherSur] = o.split('|')
      const matchingSig = sigs.find(s => s.split('|')[0] === otherSur)
      if (matchingSig && (!matchingSig.includes('|') || !o.includes('|'))) {
        return true
      }
    }
  }
  return false
}

const _authorsEquivalent = (cited, actual) => {
  const c = _authorListSignatureSets(cited)
  const a = _authorListSignatureSets(actual)
  if (c.length === 0 || a.length === 0) return false
  const shorter = c.length <= a.length ? c : a
  const longer = c.length <= a.length ? a : c
  return shorter.every(sigs => _signatureSetMatchesAny(sigs, longer))
}

/**
 * True when the "cited" and "actual" values differ ONLY in formatting,
 * not in content — i.e. the user's reference is correct under their
 * citation style and the DB record just uses canonical form. Dispatched
 * by error_type so each field uses an appropriate normaliser.
 *
 * Errors of a type we don't recognise return false (better to surface
 * a real correction than to silently hide one we can't classify).
 */
export function isCosmeticDifference(errorType, cited, actual) {
  if (cited == null || actual == null) return false
  const t = String(errorType || '').toLowerCase()
  switch (t) {
    case 'title':
      return _normalizeTitle(cited) === _normalizeTitle(actual)
    case 'year': {
      const c = _normalizeYear(cited)
      const a = _normalizeYear(actual)
      return c != null && a != null && c === a
    }
    case 'venue':
    case 'journal':
    case 'booktitle':
      return _venuesEquivalent(cited, actual)
    case 'doi':
      return _normalizeDoi(cited) === _normalizeDoi(actual)
    case 'page':
    case 'pages':
    case 'page_range':
      return _normalizePages(cited) === _normalizePages(actual)
    case 'author':
    case 'authors':
      return _authorsEquivalent(cited, actual)
    default:
      return false
  }
}

const _extractCitedActual = (issue, ref) => {
  let cited = issue?.cited
  let actual = issue?.actual_value ?? issue?.actual
  if (cited == null || actual == null) {
    const details = issue?.error_details || issue?.warning_details || issue?.message
    const parsed = parseErrorDetailsForMarkdown(details)
    if (parsed) {
      if (cited == null) cited = parsed.cited
      if (actual == null) actual = parsed.actual
    }
  }
  // Last-ditch fallback: use the ref's own field as the cited value.
  if (cited == null && ref) {
    const t = String(issue?.error_type || '').toLowerCase()
    if (t === 'title') cited = ref.title
    else if (t === 'year') cited = ref.year
    else if (t === 'venue' || t === 'journal' || t === 'booktitle') cited = ref.venue
    else if (t === 'doi') cited = ref.doi
    else if (t === 'author' || t === 'authors') {
      cited = Array.isArray(ref.authors) ? ref.authors.join(', ') : ref.authors
    }
    else if (t === 'page' || t === 'pages' || t === 'page_range') cited = ref.pages
  }
  return { cited, actual }
}

const _isStyleConformingAuthorCount = (issue, ref, style, type) => {
  if (isReviewOnlyAuthorDiff(issue?.author_list_diff) || isReviewOnlyAuthorDiff(ref?.author_list_diff)
    || ['author_list_mismatch', 'author_list_unverified'].includes(issue?.metadata_classification)) return false
  const details = String(issue?.error_details || issue?.warning_details || issue?.message || '')
  if (type !== 'author_count' && !/^author count mismatch\b/i.test(details.trim())) return false

  const cited = normalizeAuthors(ref?.authors)
  const actual = normalizeAuthors(ref?.verified_authors || _extractCitedActual(issue, ref).actual)
  if (!cited.length || cited.length >= actual.length) return false
  if (!isAuthorCountConsistentWithStyle(cited.length, actual.length, style)) return false

  // Truncation preserves the leading authors and their order.
  return cited.every((author, index) => {
    const signatures = _authorSignatureSet(author)
    return _signatureSetMatchesAny(signatures, [_authorSignatureSet(actual[index])])
  })
}

/**
 * Filter out issues that are artefacts of the citation style or are
 * purely cosmetic — same content, different presentation. Suppression
 * applies to every error_type we have a normaliser for; unknown types
 * pass through untouched so we don't accidentally hide a real
 * correction the user needs to act on.
 */
export function filterIssuesForStyle(issues, ref, style) {
  if (!Array.isArray(issues) || issues.length === 0) return issues || []
  return issues.filter(issue => {
    const errorType = String(issue?.error_type || issue?.warning_type || '').toLowerCase()
    if (errorType === 'author' || errorType === 'authors' || errorType === 'author_count') {
      return !_isStyleConformingAuthorCount(issue, ref, style, errorType)
    }
    // Style-aware venue abbreviation: when the active style permits
    // NLM-style abbreviated journal titles (Vancouver/AMA/IEEE/etc.)
    // and the cited venue is a known abbreviation of the database
    // venue, the mismatch is a false positive under that style.
    if (errorType === 'venue') {
      const { cited, actual } = _extractCitedActual(issue, ref)
      const suppressed = shouldSuppressVenueWarning({
        cited_value: cited || ref?.venue,
        actual_value: actual || issue?.ref_venue_correct,
        warning_details: issue?.warning_details || issue?.error_details,
      }, style)
      if (suppressed) return false
    }
    const { cited, actual } = _extractCitedActual(issue, ref)
    if (cited != null && actual != null && isCosmeticDifference(errorType, cited, actual)) {
      return false
    }
    return true
  })
}


function isAuthorListMembershipMismatch(issue) {
  const details = issue.error_details || issue.warning_details || ''
  return /\((not found in author list - et al case|expected author not found in cited list)\)/i.test(details)
}

export function hasAuthorListMembershipMismatch(ref) {
  return [...(ref.errors || []), ...(ref.warnings || [])].some(isAuthorListMembershipMismatch)
}

function isReviewOnlyAuthorDiff(diff) {
  return ['different', 'uncertain'].includes(diff?.status) || diff?.reason === 'institutional_authorship'
}

function hasUnsupportedAuthorCorrection(ref) {
  return ref.contributor_assessment?.status === 'uncertain'
    || isReviewOnlyAuthorDiff(ref.author_list_diff)
    || [...(ref.errors || []), ...(ref.warnings || [])].some(issue => (
      ['contributor_role_unverified', 'author_list_mismatch', 'author_list_unverified']
        .includes(issue.metadata_classification)
      || isReviewOnlyAuthorDiff(issue.author_list_diff)
      || (issue.correction_supported === false && (
        ['author', 'authors'].includes((issue.error_type || issue.warning_type || '').toLowerCase())
        || issue.ref_authors_correct
      ))
    ))
}

export function hasUnresolvedIdentity(ref) {
  const identity = ref.candidate_identity_assessment || {}
  return identity.status === 'same_work_identifier_conflict'
    || Boolean(identity.conflicting_identifiers?.length)
    || identity.possible_other_work === true
    || identity.type_assessment?.status === 'incompatible'
    || [...(ref.errors || []), ...(ref.warnings || [])].some(issue => (
      ['identifier_conflict', 'publication_type_conflict'].includes(issue.metadata_classification)
    ))
}

const correctionFieldName = field => ({
  author: 'authors', journal: 'venue', booktitle: 'venue', number: 'issue',
  chapter_pages_unverified: 'pages', publication_year: 'year', cited_url: 'url', verified_url: 'url',
}[field] || field)
const hostPublicationFields = ['edition', 'volume', 'publisher', 'series', 'isbn']

function correctionGuards(ref) {
  const fields = new Set()
  const hostFields = new Set()
  const review = ref.extraction_provenance?.review || {}
  let all = hasUnresolvedIdentity(ref) || Boolean(review.source) || ref.verification_basis === 'arxiv_preprint_fallback'
  for (const field of Object.keys(review)) {
    if (field.startsWith('host_book.')) hostFields.add(field.slice('host_book.'.length))
    else fields.add(correctionFieldName(field))
  }
  if (hasUnsupportedAuthorCorrection(ref) || hasAuthorListMembershipMismatch(ref)) fields.add('authors')
  for (const issue of [...(ref.errors || []), ...(ref.warnings || [])]) {
    if (['identifier_conflict', 'publication_type_conflict'].includes(issue.metadata_classification)) all = true
    if (issue.correction_supported !== false) continue
    const type = (issue.error_type || issue.warning_type || '').toLowerCase()
    const scopedHost = type.startsWith('host_book_')
    if (scopedHost) hostFields.add(type.slice('host_book_'.length))
    else fields.add(correctionFieldName(type))
    for (const key of Object.keys(issue)) {
      const match = key.match(/^ref_(.+)_correct$/)
      if (match && issue[key] != null && !(match[1] === 'host_book' && scopedHost)) fields.add(match[1])
    }
  }
  if (ref.book_edition_assessment?.status === 'unverified') {
    for (const field of [...publicationCorrectionFields, 'year', 'isbn', 'doi', 'arxiv_id', 'url']) fields.add(field)
  }
  if (ref.host_book_assessment?.status === 'unverified') {
    for (const field of [...hostPublicationFields, 'year', 'doi']) hostFields.add(field)
  }
  for (const field of hostPublicationFields) {
    if (fields.has('host_book') || fields.has(field) || hostFields.has(field)) {
      fields.add(field)
      hostFields.add(field)
    }
  }
  return { fields, hostFields, all }
}

export function getCorrectionCandidate(ref) {
  const candidate = ref.corrected_reference && typeof ref.corrected_reference === 'object'
    ? ref.corrected_reference
    : {}
  const safeCandidate = { ...candidate, ...(candidate.host_book && { host_book: { ...candidate.host_book } }) }
  const guards = correctionGuards(ref)
  if (guards.all) return {}
  for (const field of guards.fields) delete safeCandidate[field]
  for (const field of guards.hostFields) {
    if (safeCandidate.host_book) delete safeCandidate.host_book[field]
  }
  if (safeCandidate.host_book && !Object.keys(safeCandidate.host_book).length) delete safeCandidate.host_book
  return safeCandidate
}

const publicationCorrectionFields = ['edition', 'publisher', 'series', 'volume', 'issue', 'pages', 'article_number', 'isbn']
const isPublicationValue = (value) => (
  (typeof value === 'string' && value !== '') || (typeof value === 'number' && Number.isFinite(value))
)

// A thesis, report or patent names its issuing body and number outside the
// venue. Mirrors _document_kind_detail in backend/export.py.
const _DOCUMENT_KIND_FIELDS = ['type', 'thesis_type', 'institution', 'report_number', 'patent_number']
const _THESIS_LABELS = {
  phd: 'Ph.D. thesis', master: "Master's thesis", diploma: 'Diploma thesis', bachelor: "Bachelor's thesis",
}
// The extraction keeps a specific parsed type; it reads as [general kind, implied thesis type].
const _SPECIFIC_KINDS = {
  phdthesis: ['thesis', 'phd'], mastersthesis: ['thesis', 'master'], dissertation: ['thesis'], techreport: ['report'],
}
const _parsedType = data => String(data?.type || '').toLowerCase()
const _documentKind = data => _SPECIFIC_KINDS[_parsedType(data)]?.[0] || _parsedType(data)
const _thesisType = data => data?.thesis_type || _SPECIFIC_KINDS[_parsedType(data)]?.[1]
const _trimmed = value => String(value ?? '').trim()

const _isSnapshot = value => value !== null && typeof value === 'object' && !Array.isArray(value)

// As in backend/export.py, even an empty cited snapshot is authoritative.
export const citedSnapshot = ref => (_isSnapshot(ref?.cited_metadata) ? ref.cited_metadata
  : _isSnapshot(ref?.original_reference) ? ref.original_reference : ref)

export function citedDocumentKindData(ref) {
  const source = citedSnapshot(ref)
  return Object.fromEntries([..._DOCUMENT_KIND_FIELDS, 'bibtex_type'].map(field => [field, source?.[field]]))
}

export function formatDocumentKindDetail(data) {
  // An imported report or thesis may route verification to arXiv; the
  // BibTeX kind still describes the cited document for display.
  const bibtexType = String(data?.bibtex_type || '').toLowerCase()
  if (_parsedType(data) === 'arxiv' && _SPECIFIC_KINDS[bibtexType]) {
    data = { ...data, type: bibtexType }
  }
  const kind = _documentKind(data)
  const institution = _trimmed(data?.institution)
  if (kind === 'thesis') return [_THESIS_LABELS[_thesisType(data)] || 'Thesis', institution].filter(Boolean).join(', ')
  if (kind === 'report') {
    return [institution, ['Tech. Rep.', _trimmed(data.report_number)].filter(Boolean).join(' ')].filter(Boolean).join(', ')
  }
  if (kind === 'patent' && _trimmed(data.patent_number)) return `Patent ${_trimmed(data.patent_number)}`
  return ''
}

function getCorrectedReferenceData(ref) {
  // Verifier may attach typed URLs (doi, arxiv, journal) in
  // authoritative_urls. Surface them so the URL picker can prefer DOI
  // and arxiv over Semantic Scholar paper pages.
  const identityUnresolved = hasUnresolvedIdentity(ref)

  // Check errors and warnings for 'actual' values
  const allIssues = identityUnresolved ? [] : [...(ref.errors || []), ...(ref.warnings || [])]
  const sourceReview = ref.extraction_provenance?.review || {}
  const guards = correctionGuards(ref)
  const blocked = field => guards.all || guards.fields.has(field)
  const source = ref.cited_metadata && typeof ref.cited_metadata === 'object' ? ref.cited_metadata : ref
  const typedUrls = (Array.isArray(ref.authoritative_urls) ? ref.authoritative_urls : []).filter(link => {
    if (!link?.url || blocked('url')) return false
    if ((link.type === 'doi' || /https?:\/\/(?:dx\.)?doi\.org\//i.test(link.url)) && blocked('doi')) return false
    if ((link.type === 'arxiv' || /https?:\/\/(?:www\.)?arxiv\.org\//i.test(link.url)) && blocked('arxiv_id')) return false
    return true
  })
  const doiFromUrls = typedUrls.find(u => u.type === 'doi')?.url
  const arxivFromUrls = typedUrls.find(u => u.type === 'arxiv')?.url
  const isbn = displayReferenceValue(ref.cited_metadata?.isbn ?? ref.isbn)

  // A doi-type error/warning that names a DOI is the verifier's correction
  // and MUST win over whatever (possibly wrong) DOI the citation carried.
  // Seed corrected.doi from such an issue when present; only fall back to the
  // cited ref.doi / authoritative DOI URL when no doi-type issue named a value.
  const _doiIssueValue = (() => {
    for (const i of allIssues) {
      if (i.correction_supported === false) continue
      if (blocked('doi')) continue
      const t = (i?.error_type || i?.warning_type || '').toLowerCase()
      if (t !== 'doi') continue
      const v = parseErrorDetailsForMarkdown(i?.error_details || i?.warning_details)?.actual
        || i?.actual_value || i?.ref_doi_correct
      if (v) return _normalizeDoi(v)
    }
    return null
  })()

  const candidate = getCorrectionCandidate(ref)
  const hasCandidateValue = (field) => (
    candidate[field] !== undefined && candidate[field] !== null && candidate[field] !== ''
  )
  const hasPublicationCandidate = (field) => isPublicationValue(candidate[field])
  const flatHostCorrections = new Set(hostPublicationFields.filter(hasPublicationCandidate))
  const publication = Object.fromEntries(publicationCorrectionFields.map(field => {
    const cited = Object.prototype.hasOwnProperty.call(ref.cited_metadata || {}, field)
      ? ref.cited_metadata[field]
      : ref[field]
    const value = hasPublicationCandidate(field) ? candidate[field] : cited
    return [field, isPublicationValue(value) ? displayReferenceValue(decodeReferenceText(value)) : '']
  }))
  const corrected = {
    // `apply_correction` merges corrected_reference into the stored citation.
    // This candidate is the exact payload that Apply Fix persists. Preserve
    // each supplied field when individual issue messages contain abbreviated
    // or partial values from a lower-quality source.
    title: decodeReferenceText(candidate.title || ref.title),
    authors: candidate.authors || ((identityUnresolved || hasAuthorListMembershipMismatch(ref) || hasUnsupportedAuthorCorrection(ref))
      ? ref.cited_metadata?.authors ?? ref.authors : ref.authors),
    year: displayReferenceValue(decodeReferenceText(candidate.year || ref.year)),
    venue: displayReferenceValue(decodeReferenceText(candidate.venue || ref.venue)),
    isbn: displayReferenceValue(decodeReferenceText(candidate.isbn ?? isbn)),
    ...publication,
    doi: decodeReferenceText(candidate.doi)
      || _doiIssueValue
      || source.doi || source.DOI || (!candidate.url && !blocked('doi') && (ref.doi || (doiFromUrls ? doiFromUrls.replace(/^https?:\/\/(dx\.)?doi\.org\//i, '') : null))),
    arxivId: decodeReferenceText(candidate.arxiv_id)
      || source.arxiv_id || (!candidate.url && !blocked('arxiv_id') && (ref.arxiv_id || (arxivFromUrls ? arxivFromUrls.replace(/^https?:\/\/arxiv\.org\/abs\//i, '') : null))),
    citedUrl: candidate.url || source.cited_url || source.url || null,
    url: candidate.url || typedUrls[0]?.url || source.cited_url || source.url,
    publicationUrls: candidate.url ? [] : typedUrls,
  }
  
  for (const issue of allIssues) {
    if (issue.correction_supported === false) continue
    const errorType = (issue.error_type || issue.warning_type || '').toLowerCase()
    if (errorType.startsWith('host_book_') || issue.component === 'host_book') continue
    const sourceField = { author: 'authors', journal: 'venue', booktitle: 'venue', number: 'issue' }[errorType] || errorType
    if (blocked(sourceField) || (sourceField === 'venue' && sourceReview.journal)) continue
    if (['author', 'authors'].includes(errorType)
      && (issue.correction_supported === false || hasUnsupportedAuthorCorrection(ref))) continue
    if (issue.correction_supported !== false) {
      for (const field of publicationCorrectionFields) {
        const value = issue[`ref_${field}_correct`]
        if (!blocked(field) && !hasPublicationCandidate(field) && isPublicationValue(value)) {
          corrected[field] = displayReferenceValue(decodeReferenceText(value))
          if (hostPublicationFields.includes(field)) flatHostCorrections.add(field)
        }
      }
    }
    // Publication alternatives carry actual_value for review. The backend
    // supplies typed correction fields when a replacement is supported.
    if (publicationCorrectionFields.includes(errorType)) continue
    if (isAuthorListMembershipMismatch(issue)) continue
    const candidateField = {
      title: 'title', author: 'authors', authors: 'authors', year: 'year',
      venue: 'venue', doi: 'doi', arxiv_id: 'arxiv_id',
    }[errorType]
    // An accepted candidate has already passed the backend's match-selection
    // safeguards. Its data is what the apply endpoint merges into the cited
    // reference, so the preview must follow it field-for-field.
    if (candidateField && hasCandidateValue(candidateField)) continue
    const parsed = parseErrorDetailsForMarkdown(issue.error_details || issue.warning_details)
    // Prefer the parsed/explicit actual_value; fall back to the typed correction
    // fields the backend carries for "missing" issues (year/venue/title/authors/doi),
    // so the corrected bibtex includes exactly what the warning named.
    const typedByType = {
      title: issue.ref_title_correct,
      author: issue.ref_authors_correct,
      authors: issue.ref_authors_correct,
      year: issue.ref_year_correct,
      venue: issue.ref_venue_correct,
      doi: issue.ref_doi_correct,
      arxiv_id: issue.ref_arxiv_id_correct,
    }
    const positionalAuthorValue = decodeReferenceText(parsed?.actual || issue.actual_value)
    const actualValue = decodeReferenceText(positionalAuthorValue || typedByType[errorType])

    if (actualValue) {
      switch (errorType) {
        case 'title':
          corrected.title = actualValue
          break
        case 'author':
        case 'authors': {
          // "Author 2 mismatch" names one author, not a replacement list.
          // Preserve every surrounding cited author and update the reported
          // one-based position. This also makes historical rows display a
          // safe preview before their next server-side re-verification.
          const positionMatch = String(issue.error_details || issue.warning_details || '')
            .match(/\bauthor\s+(\d+)\s+mismatch\b/i)
          const position = positionMatch ? Number.parseInt(positionMatch[1], 10) - 1 : -1
          if (position >= 0 && positionalAuthorValue) {
            const authors = normalizeAuthors(corrected.authors)
            if (position < authors.length) {
              authors[position] = positionalAuthorValue
              corrected.authors = withEtAl(authors, hasEtAlSentinel(corrected.authors))
              break
            }
          }
          // Parse author string into array if it's a string
          if (typeof actualValue === 'string') {
            // Split on common author separators
            corrected.authors = actualValue.split(/,\s*(?:and\s+)?|;\s*|\s+and\s+/)
              .map(a => a.trim())
              .filter(a => a.length > 0)
          } else if (Array.isArray(actualValue)) {
            corrected.authors = actualValue
          }
          break
        }
        case 'year':
          corrected.year = displayReferenceValue(actualValue)
          break
        case 'venue':
          corrected.venue = displayReferenceValue(actualValue)
          break
        case 'doi':
          // Verifier-named DOI wins over the cited one (normalize off any
          // https://doi.org/ prefix so bibtex emits the bare identifier).
          corrected.doi = _normalizeDoi(actualValue)
          break
        case 'arxiv_id':
          corrected.arxivId = String(actualValue).replace(/^arxiv:/i, '').trim()
          break
      }
    }
  }
  
  // Discovery suggestions remain available in the review interface.
  
  corrected.year = displayReferenceValue(corrected.year)
  corrected.venue = displayReferenceValue(corrected.venue)
  // Database APIs commonly return authors as objects (`{name: ...}` or CSL
  // `{given, family}`), while citation exporters require strings. Normalize at
  // this shared boundary so every style renders the same candidate safely.
  corrected.literalAuthors = (Array.isArray(corrected.authors) ? corrected.authors : [corrected.authors])
    .filter(isCorporateAuthor).map(_authorToString)
  corrected.authorsIncomplete = hasEtAlSentinel(corrected.authors)
  corrected.authors = normalizeAuthors(corrected.authors)
  const sourceHost = ref.cited_metadata?.host_book ?? ref.host_book
  const host = sourceHost && typeof sourceHost === 'object' ? { ...sourceHost } : {}
  const candidateHost = candidate.host_book || {}
  if (Object.keys(host).length || Object.keys(candidateHost).length) {
    for (const field of hostPublicationFields) {
      if (!blocked(field) && flatHostCorrections.has(field)) host[field] = corrected[field]
    }
  }
  Object.assign(host, candidateHost)
  for (const issue of allIssues) {
    if (issue.correction_supported === false || blocked('host_book')) continue
    for (const [field, value] of Object.entries(issue.ref_host_book_correct || {})) {
      if (candidateHost[field] == null && !guards.hostFields.has(field) && !guards.all) host[field] = value
    }
  }
  if (Object.keys(host).length) {
    corrected.host_book = host
    corrected.isChapter = true
    corrected.venue = displayReferenceValue(decodeReferenceText(host.title || corrected.venue))
    for (const field of ['edition', 'volume', 'publisher', 'series', 'isbn']) {
      if (host[field] != null) corrected[field] = displayReferenceValue(decodeReferenceText(host[field]))
    }
    corrected.hostEditors = normalizeAuthors(host.editors)
    corrected.hostYear = host.year && String(host.year) !== String(corrected.year) ? host.year : null
  }
  // Only typed theses, reports and patents carry these fields, so every
  // other row keeps its previous export shape.
  const kindData = citedDocumentKindData(ref)
  corrected.type = kindData.type
  corrected.bibtex_type = kindData.bibtex_type
  corrected.publication_type = citedSnapshot(ref)?.publication_type
  const documentDetail = formatDocumentKindDetail(kindData)
  if (documentDetail) {
    for (const field of _DOCUMENT_KIND_FIELDS) {
      if (kindData[field] != null && kindData[field] !== '') corrected[field] = kindData[field]
    }
    corrected.type = _documentKind(kindData)
    if (_thesisType(kindData)) corrected.thesis_type = _thesisType(kindData)
    corrected.documentDetail = documentDetail
  }
  return corrected
}

/**
 * Export check results as markdown
 * @param {object} params - Export parameters
 * @param {string} params.paperTitle - Title of the paper
 * @param {string} params.paperSource - Source URL or file
 * @param {object} params.stats - Summary statistics
 * @param {array} params.references - Array of reference results
 * @returns {string} Markdown formatted report
 */
export function exportResultsAsMarkdown({ paperTitle, paperSource, stats, references, isCheckComplete = true }) {
  const lines = []
  
  // Header
  lines.push(`# SourceVerifier Report`)
  lines.push('')
  lines.push(`**Paper:** ${paperTitle || 'Unknown'}`)
  if (paperSource) {
    lines.push(`**Source:** ${paperSource}`)
  }
  lines.push(`**Date:** ${new Date().toLocaleString()}`)
  lines.push('')
  
  // Summary
  lines.push(`## Summary`)
  lines.push('')
  lines.push(`| Metric | Count |`)
  lines.push(`|--------|-------|`)
  lines.push(`| Total References | ${stats.total_refs || 0} |`)
  lines.push(`| Verified | ${stats.refs_verified ?? stats.verified_count ?? 0} |`)
  lines.push(`| With Errors | ${stats.refs_with_errors ?? 0} |`)
  lines.push(`| With Warnings | ${stats.refs_with_warnings_only ?? 0} |`)
  lines.push(`| Unverified | ${stats.unverified_count ?? 0} |`)
  lines.push('')
  lines.push(`| Issue Type | Count |`)
  lines.push(`|------------|-------|`)
  lines.push(`| Errors | ${stats.errors_count || 0} |`)
  lines.push(`| Warnings | ${stats.warnings_count || 0} |`)
  lines.push(`| Suggestions | ${stats.suggestions_count || 0} |`)
  lines.push('')
  
  // References
  lines.push(`## References`)
  lines.push('')
  
  if (!references || references.length === 0) {
    lines.push('No references found.')
  } else {
    references.forEach((ref, index) => {
      const status = (getEffectiveReferenceStatus(ref, isCheckComplete) || 'unknown').toLowerCase()
      const statusEmoji = {
        verified: '✅',
        website_verified: '✅',
        warning: '⚠️',
        error: '❌',
        suggestion: '💡',
        unverified: '❓',
      }[status] || '❓'
      
      lines.push(`### ${index + 1}. ${ref.title || ref.cited_url || 'Unknown Title'} ${statusEmoji}`)
      lines.push('')
      
      // Authors
      if (ref.authors?.length > 0) {
        lines.push(`**Authors:** ${formatAuthors(ref.authors)}`)
      }
      
      // Venue
      const venue = displayReferenceValue(ref.venue)
      if (venue) {
        lines.push(`**Venue:** ${venue}`)
      }
      
      // Year
      const year = displayReferenceValue(ref.year)
      if (year) {
        lines.push(`**Year:** ${year}`)
      }
      
      // Cited URL
      if (ref.cited_url) {
        lines.push(`**Cited URL:** ${ref.cited_url}`)
      }
      
      // Authoritative URLs
      if (ref.authoritative_urls?.length > 0) {
        lines.push('')
        lines.push('**Verified URLs:**')
        ref.authoritative_urls.forEach(urlObj => {
          const typeLabel = {
            semantic_scholar: 'Semantic Scholar',
            arxiv: 'ArXiv',
            doi: 'DOI',
            openalex: 'OpenAlex',
            openreview: 'OpenReview',
          }[urlObj.type] || urlObj.type
          lines.push(`- ${typeLabel}: ${urlObj.url}`)
        })
      }
      
      // Errors
      if (ref.errors?.length > 0) {
        const nonUnverifiedErrors = ref.errors.filter(e => e.error_type !== 'unverified')
        const unverifiedError = ref.errors.find(e => e.error_type === 'unverified')
        
        if (nonUnverifiedErrors.length > 0) {
          lines.push('')
          lines.push('**Errors:**')
          nonUnverifiedErrors.forEach(error => {
            const parsed = parseErrorDetailsForMarkdown(error.error_details)
            if (parsed) {
              lines.push(`- ❌ ${parsed.prefix}`)
              if (parsed.cited) {
                lines.push(`  - Cited: ${parsed.cited}`)
              }
              if (parsed.actual) {
                lines.push(`  - Actual: ${parsed.actual}`)
              }
            } else {
              lines.push(`- ❌ ${error.error_details || error.error_type}`)
              if (error.cited_value) {
                lines.push(`  - Cited: ${error.cited_value}`)
              }
              if (error.actual_value) {
                lines.push(`  - Actual: ${error.actual_value}`)
              }
            }
          })
        }
        
        if (isSourceUnavailableReference(ref)) {
          lines.push('', SOURCE_UNAVAILABLE_MESSAGE)
        } else if (unverifiedError && status === 'unverified') {
          lines.push('')
          lines.push(`**Could not verify:** ${unverifiedError.error_details || 'Paper not found by any checker'}`)
        }
      }
      
      // Warnings
      if (ref.warnings?.length > 0) {
        lines.push('')
        lines.push('**Warnings:**')
        ref.warnings.forEach(warning => {
          const parsed = parseErrorDetailsForMarkdown(warning.error_details)
          if (parsed) {
            lines.push(`- ⚠️ ${parsed.prefix}`)
            if (parsed.cited) {
              lines.push(`  - Cited: ${parsed.cited}`)
            }
            if (parsed.actual) {
              lines.push(`  - Actual: ${parsed.actual}`)
            }
          } else {
            lines.push(`- ⚠️ ${warning.error_details || warning.error_type}`)
            if (warning.cited_value) {
              lines.push(`  - Cited: ${warning.cited_value}`)
            }
            if (warning.actual_value) {
              lines.push(`  - Actual: ${warning.actual_value}`)
            }
          }
        })
      }
      
      // Suggestions
      if (ref.suggestions?.length > 0) {
        lines.push('')
        lines.push('**Suggestions:**')
        ref.suggestions.forEach(suggestion => {
          const text = typeof suggestion === 'string' ? suggestion : suggestion.suggestion_details
          lines.push(`- 💡 ${text}`)
        })
      }
      
      lines.push('')
      lines.push('---')
      lines.push('')
    })
  }
  
  // Use Markdown line breaks (two trailing spaces) to keep fields on separate, tight lines
  return lines.join('  \n')
}

/**
 * Download text content as a file
 * @param {string} content - File content
 * @param {string} filename - Filename to save as
 * @param {string} mimeType - MIME type of the file
 */
export function downloadAsFile(content, filename, mimeType = 'text/markdown') {
  const blob = new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

/**
 * Copy text to clipboard
 * @param {string} text - Text to copy
 * @returns {Promise<boolean>} Whether copy was successful
 */
export async function copyToClipboard(text) {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch (err) {
    console.error('Failed to copy to clipboard:', err)
    return false
  }
}

/**
 * Export check results as plain text
 * @param {object} params - Export parameters
 * @returns {string} Plain text formatted report
 */
export function exportResultsAsPlainText({ paperTitle, paperSource, stats, references, isCheckComplete = true }) {
  const lines = []
  
  lines.push('SOURCEVERIFIER REPORT')
  lines.push('='.repeat(50))
  lines.push('')
  lines.push(`Paper: ${paperTitle || 'Unknown'}`)
  if (paperSource) {
    lines.push(`Source: ${paperSource}`)
  }
  lines.push(`Date: ${new Date().toLocaleString()}`)
  lines.push('')
  lines.push('SUMMARY')
  lines.push('-'.repeat(30))
  lines.push(`Total References: ${stats.total_refs || 0}`)
  lines.push(`Verified: ${stats.refs_verified ?? stats.verified_count ?? 0}`)
  lines.push(`Errors: ${stats.errors_count || 0}`)
  lines.push(`Warnings: ${stats.warnings_count || 0}`)
  lines.push(`Unverified: ${stats.unverified_count ?? 0}`)
  lines.push('')
  lines.push('REFERENCES')
  lines.push('-'.repeat(30))
  
  if (!references || references.length === 0) {
    lines.push('No references found.')
  } else {
    references.forEach((ref, index) => {
      const status = (getEffectiveReferenceStatus(ref, isCheckComplete) || 'unknown').toUpperCase()
      lines.push('')
      lines.push(`[${index + 1}] ${ref.title || ref.cited_url || 'Unknown Title'} [${status}]`)
      if (ref.authors?.length > 0) {
        lines.push(`    Authors: ${formatAuthors(ref.authors)}`)
      }
      const year = displayReferenceValue(ref.year)
      const venue = displayReferenceValue(ref.venue)
      if (year) lines.push(`    Year: ${year}`)
      if (venue) lines.push(`    Venue: ${venue}`)
      
      if (ref.errors?.length > 0) {
        ref.errors.filter(e => e.error_type !== 'unverified').forEach(e => {
          lines.push(`    ERROR: ${e.error_details || e.error_type}`)
        })
      }
      if (ref.warnings?.length > 0) {
        ref.warnings.forEach(w => {
          lines.push(`    WARNING: ${w.error_details || w.error_type}`)
        })
      }
      const unverifiedError = ref.errors?.find(e => e.error_type === 'unverified')
      if (isSourceUnavailableReference(ref)) {
        lines.push('    ' + SOURCE_UNAVAILABLE_MESSAGE)
      } else if (unverifiedError && status === 'UNVERIFIED') {
        lines.push(`    Could not verify: ${unverifiedError.error_details || 'Paper not found by any checker'}`)
      }    })
  }
  
  return lines.join('\n')
}

/**
 * Generate a BibTeX key from reference data
 * @param {object} ref - Reference object
 * @param {number} index - Reference index for fallback
 * @returns {string} BibTeX key
 */
function generateBibtexKey(ref, index) {
  // Try to create key from first author last name + year
  let key = ''
  if (ref.authors?.length > 0) {
    const firstAuthor = ref.authors[0]
    // Extract last name (last word before any comma, or last word)
    const parts = firstAuthor.split(/[,\s]+/)
    key = parts[parts.length > 1 ? parts.length - 1 : 0] || ''
    key = key.replace(/[^a-zA-Z]/g, '').toLowerCase()
  }
  const year = displayReferenceValue(ref.year)
  if (year) {
    key += year
  }
  // Add first word of title for uniqueness
  if (ref.title) {
    const titleWord = ref.title.split(/\s+/)[0].replace(/[^a-zA-Z]/g, '').toLowerCase()
    key += titleWord
  }
  return key || `ref${index + 1}`
}

/**
 * Escape special BibTeX characters
 * @param {string} text - Text to escape
 * @returns {string} Escaped text
 */
function escapeBibtex(text) {
  if (!text) return ''
  return text
    .replace(/\\/g, '\\textbackslash{}')
    .replace(/[&%$#_{}]/g, match => '\\' + match)
    .replace(/~/g, '\\textasciitilde{}')
    .replace(/\^/g, '\\textasciicircum{}')
}

/**
 * Export a single reference as BibTeX
 * Uses corrected values from verification when available
 * @param {object} ref - Reference object
 * @param {number} index - Reference index
 * @returns {string} BibTeX entry
 */
export function exportReferenceAsBibtex(ref, index = 0) {
  // Get corrected data (uses actual values from errors/warnings)
  const corrected = getCorrectedReferenceData(ref)
  
  const key = generateBibtexKey({ ...ref, ...corrected, authors: corrected.authors }, index)
  const lines = []
  
  // Determine entry type
  const venue = (corrected.venue || '').toLowerCase()
  let entryType = 'article'
  if (corrected.isChapter) {
    entryType = 'incollection'
  } else if (corrected.edition || corrected.isbn || ['book', 'whole-book', 'monograph'].includes(corrected.bibtex_type || corrected.type)) {
    entryType = 'book'
  } else if (venue.includes('conference') || venue.includes('proceedings') || venue.includes('workshop')) {
    entryType = 'inproceedings'
  } else if (venue.includes('arxiv') || corrected.arxivUrl || ref.cited_url?.includes('arxiv')) {
    entryType = 'misc'
  }
  // A typed thesis, report or patent uses its own entry, as in backend/export.py.
  const kindLines = []
  const kind = corrected.documentDetail ? _documentKind(corrected) : ''
  if (kind === 'thesis') {
    entryType = corrected.thesis_type === 'phd' ? 'phdthesis' : 'mastersthesis'
    if (_trimmed(corrected.institution)) kindLines.push(`  school = {${escapeBibtex(_trimmed(corrected.institution))}},`)
    if (['diploma', 'bachelor'].includes(corrected.thesis_type)) {
      kindLines.push(`  type = {${_THESIS_LABELS[corrected.thesis_type]}},`)
    }
  } else if (kind === 'report') {
    entryType = 'techreport'
    for (const [field, bibtexField] of [['institution', 'institution'], ['report_number', 'number']]) {
      if (_trimmed(corrected[field])) kindLines.push(`  ${bibtexField} = {${escapeBibtex(_trimmed(corrected[field]))}},`)
    }
  } else if (kind === 'patent') {
    entryType = 'misc'
    kindLines.push(`  note = {Patent ${escapeBibtex(_trimmed(corrected.patent_number))}},`)
  }
  if (['phdthesis', 'mastersthesis'].includes(corrected.bibtex_type)) entryType = corrected.bibtex_type
  
  lines.push(`@${entryType}{${key},`)
  
  // Title
  if (corrected.title) {
    lines.push(`  title = {${escapeBibtex(corrected.title)}},`)
  }
  
  // Authors
  if (corrected.authors?.length > 0) {
    const authorStr = corrected.authors.map(a => {
      const escaped = escapeBibtex(a)
      return isCorporateAuthor(a) || corrected.literalAuthors.includes(a) ? `{${escaped}}` : escaped
    }).join(' and ')
    lines.push(`  author = {${authorStr}},`)
  }
  
  // Year
  if (corrected.year) {
    lines.push(`  year = {${corrected.year}},`)
  }
  if (entryType === 'book' || entryType === 'incollection') {
    for (const field of ['edition', 'isbn']) {
      if (corrected[field]) lines.push(`  ${field} = {${escapeBibtex(corrected[field])}},`)
    }
  }
  if (corrected.hostEditors?.length) lines.push(`  editor = {${corrected.hostEditors.map(escapeBibtex).join(' and ')}},`)
  if (corrected.hostYear) lines.push(`  note = {Containing book publication year: ${corrected.hostYear}},`)
  for (const [field, bibtexField] of [
    ['volume', 'volume'], ['issue', kind === 'report' ? 'issue' : 'number'], ['pages', 'pages'],
    ['article_number', 'eid'], ['publisher', 'publisher'], ['series', 'series'],
  ]) {
    if (corrected[field]) {
      lines.push(`  ${bibtexField} = {${escapeBibtex(corrected[field])}},`)
    }
  }
  lines.push(...kindLines)
  
  // Venue
  if (corrected.venue) {
    if (entryType === 'inproceedings' || entryType === 'incollection') {
      lines.push(`  booktitle = {${escapeBibtex(corrected.venue)}},`)
    } else if (entryType === 'article') {
      lines.push(`  journal = {${escapeBibtex(corrected.venue)}},`)
    }
  }
  
  // URL - prefer arXiv from suggestions, then DOI, then authoritative URLs, then cited URL
  if (corrected.arxivUrl) {
    lines.push(`  url = {${corrected.arxivUrl}},`)
    // Extract arXiv ID
    const arxivMatch = corrected.arxivUrl.match(/arxiv\.org\/abs\/(.+)/)
    if (arxivMatch) {
      lines.push(`  eprint = {${arxivMatch[1]}},`)
      lines.push(`  archiveprefix = {arXiv},`)
    }
  } else if (corrected.doi) {
    // Prefer the corrected/verified DOI (a doi-type error/warning wins over the
    // cited ref.doi via getCorrectedReferenceData). corrected.doi is already
    // normalized to the bare identifier (no https://doi.org/ prefix).
    lines.push(`  doi = {${corrected.doi}},`)
  } else {
    const publicationUrls = corrected.publicationUrls
    const doiUrl = publicationUrls.find(u => u.type === 'doi')
    const arxivUrl = publicationUrls.find(u => u.type === 'arxiv')

    if (doiUrl) {
      // Extract DOI from URL
      const doiMatch = doiUrl.url.match(/doi\.org\/(.+)/)
      if (doiMatch) {
        lines.push(`  doi = {${doiMatch[1]}},`)
      } else {
        lines.push(`  url = {${doiUrl.url}},`)
      }
    } else if (arxivUrl) {
      lines.push(`  url = {${arxivUrl.url}},`)
      // Extract arXiv ID
      const arxivMatch = arxivUrl.url.match(/arxiv\.org\/abs\/(.+)/)
      if (arxivMatch) {
        lines.push(`  eprint = {${arxivMatch[1]}},`)
        lines.push(`  archiveprefix = {arXiv},`)
      }
    } else if (corrected.url) {
      lines.push(`  url = {${corrected.url}},`)
    }
  }
  
  lines.push('}')
  
  return lines.join('\n')
}

/**
 * Export all references as BibTeX
 * @param {object} params - Export parameters
 * @returns {string} BibTeX formatted entries
 */
export function exportResultsAsBibtex({ references }) {
  if (!references || references.length === 0) {
    return '% No references found'
  }

  const entries = references.map((ref, index) => exportReferenceAsBibtex(ref, index))
  return entries.join('\n\n')
}

/**
 * Flatten a reference into a single JSON record suitable for line-delimited
 * JSON or row-based CSV consumption. Matches the structured fields the CLI
 * --report-format json/jsonl produces so downstream consumers see the same
 * shape regardless of which path produced the report.
 */
function _flattenReferenceForReport(ref, index, paperTitle, paperSource, isCheckComplete = true) {
  const unavailable = isSourceUnavailableReference(ref)
  const errors = (ref.errors || []).map(issue => unavailable && String(issue?.error_type || '').toLowerCase() === 'unverified'
    ? SOURCE_UNAVAILABLE_MESSAGE : formatIssueLine(issue))
  const warnings = (ref.warnings || []).map(formatIssueLine)
  return {
    index,
    paper_title: paperTitle || '',
    paper_source: paperSource || '',
    cited_title: ref.title || '',
    cited_authors: ref.authors || '',
    cited_year: displayReferenceValue(ref.year) || '',
    cited_venue: displayReferenceValue(ref.venue) || '',
    cited_doi: ref.doi || '',
    cited_arxiv_id: ref.arxiv_id || '',
    cited_url: ref.cited_url || '',
    matched_db: ref.matched_db || '',
    verified_url: ref.verified_url || '',
    status: getEffectiveReferenceStatus(ref, isCheckComplete) || '',
    error_count: errors.length,
    warning_count: warnings.length,
    errors,
    warnings,
  }
}

export function exportResultsAsJsonl({ paperTitle, paperSource, references, isCheckComplete = true }) {
  if (!references || references.length === 0) return ''
  return references
    .map((ref, i) => JSON.stringify(_flattenReferenceForReport(ref, i + 1, paperTitle, paperSource, isCheckComplete)))
    .join('\n')
}

function _csvField(value) {
  if (value === null || value === undefined) return ''
  let s = Array.isArray(value) ? value.join(' | ') : String(value)
  if (/[,"\n]/.test(s)) {
    s = '"' + s.replace(/"/g, '""') + '"'
  }
  return s
}

export function exportResultsAsCsv({ paperTitle, paperSource, references, isCheckComplete = true }) {
  const columns = [
    'index', 'paper_title', 'paper_source',
    'cited_title', 'cited_authors', 'cited_year', 'cited_venue', 'cited_doi',
    'cited_arxiv_id', 'cited_url', 'matched_db', 'verified_url', 'status',
    'error_count', 'warning_count', 'errors', 'warnings',
  ]
  const header = columns.join(',')
  if (!references || references.length === 0) return header
  const rows = references.map((ref, i) => {
    const flat = _flattenReferenceForReport(ref, i + 1, paperTitle, paperSource, isCheckComplete)
    return columns.map(c => _csvField(flat[c])).join(',')
  })
  return [header, ...rows].join('\n')
}

/**
 * Export a single reference as plain text (ACM format)
 * Uses corrected values from verification when available
 * Format: Authors. Year. Title. Venue. URL
 * @param {object} ref - Reference object
 * @returns {string} Plain text citation
 */
export function exportReferenceAsPlainText(ref) {
  // Get corrected data (uses actual values from errors/warnings)
  const corrected = getCorrectedReferenceData(ref)
  const parts = []
  
  // Authors (required or placeholder)
  if (corrected.authors?.length > 0) {
    parts.push(formatAuthors(withEtAl(corrected.authors, corrected.authorsIncomplete)).replace(/\.$/, ''))
  }
  
  // Year
  if (corrected.year) {
    parts.push(corrected.year)
  }
  
  // Title (required)
  if (corrected.title) {
    parts.push(corrected.title)
  }
  if (corrected.documentDetail) parts.push(corrected.documentDetail)
  if (corrected.edition) parts.push(corrected.edition.replace(/\.$/, ''))
  if (corrected.volume) parts.push(`vol. ${corrected.volume}`)
  if (corrected.issue) parts.push(`no. ${corrected.issue}`)
  if (corrected.pages) parts.push(`pp. ${corrected.pages}`)
  if (corrected.article_number) parts.push(`article ${corrected.article_number}`)
  if (corrected.series) parts.push(corrected.series)
  if (corrected.publisher && corrected.publisher !== corrected.venue) parts.push(corrected.publisher)
  if (corrected.isbn) parts.push(`ISBN ${corrected.isbn}`)
  if (corrected.hostEditors?.length) parts.push(`edited by ${corrected.hostEditors.join(', ')}`)
  if (corrected.hostYear) parts.push(`book year ${corrected.hostYear}`)
  
  // Venue
  if (corrected.venue) {
    parts.push(corrected.venue)
  }
  
  // Build citation
  let citation = parts.join('. ')
  if (citation && !citation.endsWith('.')) {
    citation += '.'
  }
  
  // Append a publishable URL: DOI > ArXiv > original cited URL. Skips
  // the Semantic Scholar / OpenAlex lookup URLs that show up in the
  // verifier's authoritative_urls field — those aren't valid citations.
  const url = _preferredCitationUrl(corrected)
  // A cited bare URL is its own title.
  if (url && url !== corrected.title) {
    citation += ` ${url}`
  }

  return citation
}

/**
 * Pick the URL that actually belongs in a published citation.
 *
 * Verifier-internal URLs (Semantic Scholar paper pages, OpenAlex API
 * endpoints) match SourceVerifier's lookup record but they're not what an
 * author would put in a bibliography. Prefer, in order:
 *   1. DOI URL              — canonical, used by every modern style
 *   2. ArXiv URL            — when the work is a preprint
 *   3. Original cited URL   — if the author already had a non-S2/non-OA URL
 *   4. Verifier URL         — fallback only
 *
 * Returns `null` when no useful URL exists, so style formatters can skip
 * the URL field entirely instead of emitting a junk Semantic Scholar link.
 */
function _preferredCitationUrl(corrected) {
  const looksInternal = (u) => {
    if (!u) return true
    const s = String(u).toLowerCase()
    return s.includes('semanticscholar.org/paper') ||
           s.includes('api.openalex.org') ||
           s.includes('openalex.org/works')
  }
  if (corrected.doi) {
    const doi = String(corrected.doi).replace(/^https?:\/\/(dx\.)?doi\.org\//i, '').trim()
    if (doi) return `https://doi.org/${doi}`
  }
  if (corrected.arxivUrl) return corrected.arxivUrl
  if (corrected.arxivId) return `https://arxiv.org/abs/${String(corrected.arxivId).replace(/^arxiv:/i, '').trim()}`
  if (corrected.citedUrl && !looksInternal(corrected.citedUrl)) return corrected.citedUrl
  if (corrected.url && !looksInternal(corrected.url)) return corrected.url
  return null
}

/* -------------------------------------------------------------------------
 * Citation-style formatters.
 *
 * Approximate, not pedantic. Goal: produce a string the user can paste into
 * their bibliography and tidy up by hand. Each style operates on the
 * corrected metadata (post-verification) so the output already incorporates
 * SourceVerifier's fixes.
 * -----------------------------------------------------------------------*/

function _splitAuthorName(rawName, literalAuthors = []) {
  if (!rawName) return { first: '', last: '', initials: '' }
  if (isCorporateAuthor(rawName) || literalAuthors.includes(rawName)) return { first: '', last: '', initials: '' }
  const name = String(rawName).trim().replace(/\s+/g, ' ')
  // "Lastname, Firstname Middle" form
  if (name.includes(',')) {
    const [last, rest] = name.split(',', 2).map(s => s.trim())
    const givenParts = (rest || '').split(/\s+/).filter(Boolean)
    const initials = _formatGivenInitials(givenParts)
    return { first: rest || '', last, initials }
  }
  // "Firstname Middle Lastname" form
  const parts = name.split(/\s+/)
  if (parts.length === 1) return { first: '', last: parts[0], initials: '' }
  const last = parts.pop()
  const first = parts.join(' ')
  const initials = _formatGivenInitials(parts)
  return { first, last, initials }
}

function _formatGivenInitials(parts) {
  return parts.flatMap(part => {
    const compact = part.replace(/[.-]/g, '')
    if (/[.-]/.test(part) && /^[A-Za-z]{2,4}$/.test(compact)) {
      return [...compact]
    }
    return part[0] ? [part[0]] : []
  }).map(initial => `${initial.toUpperCase()}.`).join(' ')
}

function _authorsArray(authors) {
  return normalizeAuthors(authors)
}

function _formatAuthorsAPA(authors, literalAuthors, incomplete) {
  const list = _authorsArray(authors).map(a => {
    const { last, initials } = _splitAuthorName(a, literalAuthors)
    return last ? `${last}, ${initials}`.trim() : a
  })
  if (list.length === 0) return ''
  if (incomplete) return withEtAl(list, true).join(', ')
  if (list.length === 1) return list[0]
  if (list.length === 2) return `${list[0]}, & ${list[1]}`
  if (list.length <= 20) return list.slice(0, -1).join(', ') + ', & ' + list.slice(-1)
  return list.slice(0, 19).join(', ') + ', ... ' + list[list.length - 1]
}

function _formatAuthorsMLA(authors, literalAuthors, incomplete) {
  const list = _authorsArray(authors)
  if (list.length === 0) return ''
  const first = (() => {
    const { first, last } = _splitAuthorName(list[0], literalAuthors)
    return last ? `${last}, ${first}`.trim() : list[0]
  })()
  if (incomplete) return `${first}, et al`
  if (list.length === 1) return first
  if (list.length === 2) return `${first}, and ${list[1]}`
  return `${first}, et al`
}

function _formatAuthorsIEEE(authors, literalAuthors, incomplete) {
  const list = _authorsArray(authors).map(a => {
    const { last, initials } = _splitAuthorName(a, literalAuthors)
    return last ? `${initials} ${last}`.trim() : a
  })
  if (list.length === 0) return ''
  if (list.length <= 6) return withEtAl(list, incomplete).join(', ')
  return list.slice(0, 6).join(', ') + ', et al.'
}

function _formatAuthorsVancouver(authors, literalAuthors, incomplete) {
  const list = _authorsArray(authors).map(a => {
    const { last, initials } = _splitAuthorName(a, literalAuthors)
    return last ? `${last} ${initials.replace(/\./g, '').replace(/\s+/g, '')}`.trim() : a
  })
  if (list.length === 0) return ''
  if (list.length <= 6) return withEtAl(list, incomplete).join(', ')
  return list.slice(0, 6).join(', ') + ', et al.'
}

function _formatAuthorsChicago(authors, literalAuthors, incomplete) {
  const list = _authorsArray(authors)
  if (list.length === 0) return ''
  const first = (() => {
    const { first, last } = _splitAuthorName(list[0], literalAuthors)
    return last ? `${last}, ${first}`.trim() : list[0]
  })()
  if (list.length <= 10) return withEtAl([first, ...list.slice(1)], incomplete).join(', ')
  return `${first}, et al.`
}

/**
 * Citation styles supported by the Corrections tab.
 */
export const CITATION_STYLES = [
  { id: 'bibtex', label: 'BibTeX' },
  { id: 'plaintext', label: 'Plain text (ACM)' },
  { id: 'apa', label: 'APA 7th' },
  { id: 'mla', label: 'MLA 9th' },
  { id: 'chicago', label: 'Chicago author-date' },
  { id: 'ieee', label: 'IEEE' },
  { id: 'vancouver', label: 'Vancouver' },
  { id: 'bibitem', label: 'LaTeX \\bibitem' },
]

// Default options-per-style. Overridable per call via the `options` arg.
// `max_authors`: keep at most N authors, then add the et-al suffix.
// `et_al_threshold`: list size at which we even consider abbreviating.
// `include_url`: append the preferred URL when present.
export const CITATION_STYLE_DEFAULTS = {
  bibtex: { include_url: true, max_authors: null, et_al_threshold: null },
  plaintext: { include_url: true, max_authors: null, et_al_threshold: null },
  apa: { include_url: true, max_authors: 20, et_al_threshold: 21 },
  mla: { include_url: true, max_authors: 1, et_al_threshold: 3 },
  chicago: { include_url: true, max_authors: 1, et_al_threshold: 4 },
  ieee: { include_url: true, max_authors: 6, et_al_threshold: 7 },
  vancouver: { include_url: true, max_authors: 6, et_al_threshold: 7 },
  bibitem: { include_url: true, max_authors: 6, et_al_threshold: 7 },
}

const _CUSTOM_STYLES_KEY = 'refchecker:custom-citation-styles'

export function listCustomCitationStyles() {
  try {
    const raw = localStorage.getItem(_CUSTOM_STYLES_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed : []
  } catch { return [] }
}

export function saveCustomCitationStyle(style) {
  if (!style || !style.id || !style.template) return
  const all = listCustomCitationStyles().filter(s => s.id !== style.id)
  all.push(style)
  try { localStorage.setItem(_CUSTOM_STYLES_KEY, JSON.stringify(all)) } catch { /* storage may be blocked; persistence is best-effort */ }
}

export function deleteCustomCitationStyle(id) {
  const all = listCustomCitationStyles().filter(s => s.id !== id)
  try { localStorage.setItem(_CUSTOM_STYLES_KEY, JSON.stringify(all)) } catch { /* storage may be blocked; persistence is best-effort */ }
}

// Truncate an author list to N entries with "et al." suffix when there
// are more than `threshold` (so we don't abbreviate 2 authors to "X et al.")
function _applyAuthorCap(formatted, authors, maxAuthors, etAlThreshold) {
  if (!Array.isArray(authors) || authors.length === 0) return formatted
  if (!maxAuthors || maxAuthors <= 0) return formatted
  if (etAlThreshold && authors.length < etAlThreshold) return formatted
  if (authors.length <= maxAuthors) return formatted
  // The formatter already produced something — replace the trailing tail
  // with the truncated form. We rebuild from scratch using the same
  // separator the source used (comma) since that's the lowest common
  // denominator across APA/IEEE/Vancouver/etc.
  const head = authors.slice(0, maxAuthors).join(', ')
  return `${head}, et al.`
}

// Render a user-defined template against a corrected ref. Supported
// placeholders: {authors}, {title}, {year}, {venue}, {doi}, {arxiv_id},
// {url}, {index}. Unknown placeholders are left intact.
function _renderCustomTemplate(template, corrected, index) {
  const url = _preferredCitationUrl(corrected) || ''
  const authors = withEtAl(corrected.authors, corrected.authorsIncomplete).join(', ')
  const map = {
    authors,
    title: corrected.title || '',
    year: corrected.year || '',
    venue: corrected.venue || '',
    doi: corrected.doi || '',
    arxiv_id: corrected.arxiv_id || '',
    url,
    index: String((index || 0) + 1),
  }
  return template.replace(/\{(\w+)\}(\.?)/g, (m, k, period) => {
    if (!(k in map)) return m
    return k === 'authors' && period ? endWithPeriod(authors) : map[k] + period
  })
}

export function exportReferenceAsStyle(ref, style, index = 0, options = null) {
  const corrected = getCorrectedReferenceData(ref)
  // Custom styles use the `custom:<id>` namespace.
  if (style && style.startsWith('custom:')) {
    const id = style.slice('custom:'.length)
    const def = listCustomCitationStyles().find(s => s.id === id)
    if (def) {
      return _renderCustomTemplate(def.template, corrected, index)
    }
    return exportReferenceAsPlainText(ref)
  }

  // Merge per-call options on top of the per-style defaults.
  const opts = { ...(CITATION_STYLE_DEFAULTS[style] || {}), ...(options || {}) }
  const rawUrl = _preferredCitationUrl(corrected)
  const url = opts.include_url === false || rawUrl === corrected.title ? '' : rawUrl
  const isBook = !corrected.isChapter && Boolean(corrected.edition || corrected.isbn || ['book', 'whole-book', 'monograph'].includes(corrected.bibtex_type || corrected.type))
  const mainVenue = isBook ? corrected.publisher || corrected.venue : corrected.venue || corrected.publisher
  const title = corrected.title || ''
  const year = corrected.year || ''
  const edition = corrected.edition
  const volume = corrected.volume && `vol. ${corrected.volume}`
  const bookDetails = [edition, isBook && volume, isBook && corrected.series].filter(Boolean).join(', ')
  const venue = [
    mainVenue, corrected.documentDetail, !isBook && volume,
    corrected.issue && `no. ${corrected.issue}`,
    corrected.pages && `pp. ${corrected.pages}`,
    corrected.article_number && `article ${corrected.article_number}`,
    !isBook && corrected.series,
    corrected.isChapter && corrected.publisher,
    corrected.hostEditors?.length && `edited by ${corrected.hostEditors.join(', ')}`,
    corrected.hostYear && `book year ${corrected.hostYear}`,
    corrected.isbn && `ISBN ${corrected.isbn}`,
  ].filter(Boolean).join(', ')
  const cap = (formatted) => _applyAuthorCap(formatted, corrected.authors, opts.max_authors, opts.et_al_threshold)

  switch (style) {
    case 'bibtex':
      return exportReferenceAsBibtex(ref, index)
    case 'plaintext':
      return exportReferenceAsPlainText(ref)
    case 'apa': {
      // Author, F. M. (Year). Title. Venue. URL
      const authors = cap(_formatAuthorsAPA(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const parts = []
      if (authors) parts.push(endWithPeriod(authors))
      if (year) parts.push(`(${year}).`)
      if (title) parts.push(`${title}${title.endsWith('.') ? '' : '.'}`)
      if (bookDetails) parts.push(`(${bookDetails}).`)
      if (venue) parts.push(`${venue}.`)
      if (url) parts.push(url)
      return parts.join(' ')
    }
    case 'mla': {
      // Author. "Title." Venue, Year, URL.
      const authors = cap(_formatAuthorsMLA(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const parts = []
      if (authors) parts.push(endWithPeriod(authors))
      if (title) parts.push(`"${title}."`)
      const tail = [bookDetails, venue, year].filter(Boolean).join(', ')
      if (tail) parts.push(`${tail}.`)
      if (url) parts.push(url)
      return parts.join(' ')
    }
    case 'chicago': {
      // Last, First, and Co Author. Year. "Title." Venue. URL.
      const authors = cap(_formatAuthorsChicago(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const parts = []
      if (authors) parts.push(endWithPeriod(authors))
      if (year) parts.push(`${year}.`)
      if (title) parts.push(`"${title}."`)
      if (bookDetails) parts.push(bookDetails.replace(/\.?$/, '.'))
      if (venue) parts.push(`${venue}.`)
      if (url) parts.push(url)
      return parts.join(' ')
    }
    case 'ieee': {
      // F. M. Last, "Title," Venue, Year. [Online]. Available: URL
      const authors = cap(_formatAuthorsIEEE(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const parts = []
      if (authors) parts.push(`${authors},`)
      if (title) parts.push(`"${title},"`)
      const tail = [bookDetails, venue, year].filter(Boolean).join(', ')
      if (tail) parts.push(`${tail}.`)
      if (url) parts.push(`[Online]. Available: ${url}`)
      return parts.join(' ')
    }
    case 'vancouver': {
      // Last FM, Co N. Title. Venue. Year. URL
      const authors = cap(_formatAuthorsVancouver(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const parts = []
      if (authors) parts.push(endWithPeriod(authors))
      if (title) parts.push(`${title}.`)
      if (bookDetails) parts.push(bookDetails.replace(/\.?$/, '.'))
      if (venue) parts.push(`${venue}.`)
      if (year) parts.push(`${year}.`)
      if (url) parts.push(`Available from: ${url}`)
      return parts.join(' ')
    }
    case 'bibitem': {
      // \bibitem{key} F. M. Last, "Title," Venue, Year.
      const key = (ref.bibtex_key || `ref${index + 1}`).replace(/[^A-Za-z0-9_-]/g, '')
      const authors = cap(_formatAuthorsIEEE(corrected.authors, corrected.literalAuthors, corrected.authorsIncomplete))
      const tail = [bookDetails, venue, year].filter(Boolean).join(', ')
      const body = [authors && `${authors},`, title && `"${title},"`, tail && `${tail}.`, url].filter(Boolean).join(' ')
      return `\\bibitem{${key}} ${body}`
    }
    default:
      return exportReferenceAsPlainText(ref)
  }
}

export function exportResultsAsStyle(references, style) {
  if (!references || references.length === 0) return ''
  if (style === 'bibtex') return exportResultsAsBibtex({ references })
  return references.map((r, i) => exportReferenceAsStyle(r, style, i)).join('\n\n')
}

/**
 * Export a single reference as Markdown with elements on separate lines
 * Uses corrected values from verification when available
 * @param {object} ref - Reference object
 * @returns {string} Markdown citation
 */
export function exportReferenceAsMarkdown(ref) {
  // Get corrected data (uses actual values from errors/warnings)
  const corrected = getCorrectedReferenceData(ref)
  const lines = []
  
  // Title (bold) - first line
  if (corrected.title) {
    lines.push(`**${corrected.title}**`)
  }
  
  // Authors
  if (corrected.authors?.length > 0) {
    lines.push(`**Authors:** ${formatAuthors(withEtAl(corrected.authors, corrected.authorsIncomplete))}`)
  }
  
  // Venue (italic)
  if (corrected.venue) {
    lines.push(`**Venue:** *${corrected.venue}*`)
  }
  if (corrected.documentDetail) {
    lines.push(`**Details:** ${corrected.documentDetail}`)
  }
  
  // Year
  if (corrected.year) {
    lines.push(`**Year:** ${corrected.year}`)
  }
  
  // Add arXiv URL if suggested, otherwise use authoritative URL
  const url = corrected.arxivUrl || corrected.url
  if (url) {
    lines.push(`**URL:** ${url}`)
  }
  
  return lines.join('\n')
}

// ── RIS / Zotero / Mendeley / EndNote / Rayyan import format ───────────
// RIS is the de-facto interchange format for reference managers. Every
// major tool (Zotero, EndNote, Mendeley, Rayyan, RefWorks, Papers, etc.)
// can import it directly via "File → Import" / drag-drop.

const _RIS_DOCUMENT_TYPES = { thesis: 'THES', report: 'RPRT', patent: 'PAT' }

function _risTypeFor(ref, publicationType = '') {
  // A typed document kind wins; the venue heuristic covers untyped rows.
  const documentType = ref.documentDetail && _RIS_DOCUMENT_TYPES[_documentKind(ref)]
  if (documentType) return documentType
  if (ref.isChapter) return 'CHAP'
  if (ref.edition || ref.isbn) return 'BOOK'
  // A confirmed journal article stays one even if it also has an arXiv identifier.
  if (String(publicationType || '').toLowerCase() === 'journal-article') return 'JOUR'
  const venue = (ref.venue || '').toLowerCase()
  if (ref.arxivId || venue.includes('arxiv')) return 'GEN'
  if (venue.includes('proceedings') || venue.includes('workshop') || venue.includes('conference')) return 'CPAPER'
  if (venue.includes('thesis') || venue.includes('dissertation')) return 'THES'
  if (venue.includes('book')) return 'BOOK'
  return 'JOUR'
}

function _risAuthorList(authors) {
  if (!authors) return []
  if (Array.isArray(authors)) return authors.filter(Boolean)
  return String(authors)
    .split(/\s+and\s+|;|,(?![\w\s]+\.\s*[A-Z])/i)
    .map(a => a.trim())
    .filter(Boolean)
}

export function exportReferenceAsRIS(ref, index = 0) {
  const corrected = getCorrectedReferenceData(ref)
  const type = _risTypeFor(corrected, corrected.publication_type || corrected.type)
  const lines = [`TY  - ${type}`]
  if (corrected.title) lines.push(`TI  - ${corrected.title}`)
  for (const a of _risAuthorList(corrected.authors)) {
    lines.push(`AU  - ${a}`)
  }
  if (corrected.year) lines.push(`PY  - ${corrected.year}`)
  if (corrected.venue) lines.push(type === 'JOUR' ? `JO  - ${corrected.venue}` : `T2  - ${corrected.venue}`)
  if (corrected.isChapter) {
    for (const editor of corrected.hostEditors || []) lines.push(`A2  - ${editor}`)
  }
  if (type === 'CHAP' || type === 'BOOK') {
    for (const [field, tag] of [['edition', 'ET'], ['volume', 'VL'], ['publisher', 'PB'], ['isbn', 'SN']]) {
      if (corrected[field]) lines.push(`${tag}  - ${corrected[field]}`)
    }
  }
  if (corrected.isChapter) {
    if (corrected.pages) {
      const [first, last] = String(corrected.pages).split(/[-–—]/, 2)
      lines.push(`SP  - ${first}`)
      if (last) lines.push(`EP  - ${last}`)
    }
    if (corrected.hostYear) lines.push(`N1  - Containing book publication year: ${corrected.hostYear}`)
  }
  if (corrected.documentDetail) {
    if (corrected.institution && type !== 'PAT') lines.push(`PB  - ${_trimmed(corrected.institution)}`)
    if (type === 'THES' && _THESIS_LABELS[corrected.thesis_type]) lines.push(`M3  - ${_THESIS_LABELS[corrected.thesis_type]}`)
    const number = type === 'RPRT' ? corrected.report_number : type === 'PAT' ? corrected.patent_number : null
    if (_trimmed(number)) lines.push(`M1  - ${_trimmed(number)}`)
  }
  if (corrected.doi) lines.push(`DO  - ${corrected.doi}`)
  // getCorrectedReferenceData names the cited or corrected identifier arxivId.
  if (corrected.arxivId) lines.push(`AN  - arXiv:${String(corrected.arxivId).replace(/^arxiv:/i, '').trim()}`)
  const url = _preferredCitationUrl(corrected)
  if (url) lines.push(`UR  - ${url}`)
  // ID is what Rayyan/EndNote use for de-dup; index is a fine fallback
  lines.push(`ID  - ref-${index + 1}`)
  lines.push('ER  - ')
  return lines.join('\n')
}

export function exportResultsAsRIS({ references }) {
  if (!references || references.length === 0) return ''
  return references.map((r, i) => exportReferenceAsRIS(r, i)).join('\n\n') + '\n'
}

// ── Sort modes for any "export the bibliography" path ─────────────────

export const REFERENCE_SORT_MODES = [
  { id: 'citation', label: 'Citation order (as cited in paper)' },
  { id: 'alphabetical', label: 'Alphabetical (by first author)' },
  { id: 'year-desc', label: 'Year (newest first)' },
  { id: 'year-asc', label: 'Year (oldest first)' },
]

function _firstAuthorKey(ref) {
  const corrected = getCorrectedReferenceData(ref)
  const a = corrected.authors
  let first = ''
  if (Array.isArray(a)) first = a[0] || ''
  else if (typeof a === 'string') first = a.split(/,|;|\s+and\s+/i)[0] || ''
  // Pull the longest token (usually surname). Strip diacritics for sort.
  const parts = first.split(/\s+/).filter(Boolean)
  const surname = parts.length ? parts.reduce((acc, p) => (p.length > acc.length ? p : acc), '') : ''
  return surname.normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
}

export function sortReferencesForExport(references, mode = 'citation') {
  const arr = (references || []).slice()
  switch (mode) {
    case 'alphabetical':
      return arr.sort((a, b) => {
        const ak = _firstAuthorKey(a)
        const bk = _firstAuthorKey(b)
        if (ak && bk && ak !== bk) return ak < bk ? -1 : 1
        if (ak && !bk) return -1
        if (!ak && bk) return 1
        return (a.index || 0) - (b.index || 0)
      })
    case 'year-desc':
      return arr.sort((a, b) => (Number(b.year || 0)) - (Number(a.year || 0)))
    case 'year-asc':
      return arr.sort((a, b) => (Number(a.year || 0)) - (Number(b.year || 0)))
    case 'citation':
    default:
      return arr.sort((a, b) => (a.index || 0) - (b.index || 0))
  }
}

// ── Original-vs-corrected diff exports ──────────────────────────────
// Side-by-side view of "as cited" → "corrected" for every reference
// that the verifier suggested a fix for. Useful when handing the
// list to a co-author or to a journal-side editor.

function _citedShellForDiff(ref) {
  return {
    title: ref.title,
    authors: ref.authors,
    year: ref.year,
    venue: ref.venue,
    doi: ref.doi,
    arxiv_id: ref.arxiv_id,
    cited_url: ref.cited_url,
  }
}

function _correctedShellForDiff(ref) {
  const c = getCorrectionCandidate(ref)
  return {
    title: c.title || ref.title,
    authors: c.authors || ref.authors,
    year: c.year || ref.year,
    venue: c.venue || ref.venue,
    doi: c.doi || ref.doi,
    arxiv_id: c.arxiv_id || ref.arxiv_id,
  }
}

function _refHasCorrection(ref) {
  const c = getCorrectionCandidate(ref)
  return Object.keys(c).some(k => c[k] != null && c[k] !== '')
}

export function exportDiffAsMarkdown({ paperTitle, references, style = 'apa', options = null }) {
  const lines = []
  if (paperTitle) lines.push(`# Reference corrections for "${paperTitle}"\n`)
  let n = 0
  for (let i = 0; i < (references || []).length; i++) {
    const r = references[i]
    if (!_refHasCorrection(r)) continue
    n += 1
    const cited = exportReferenceAsStyle(_citedShellForDiff(r), style, i, options)
    const corrected = exportReferenceAsStyle(_correctedShellForDiff(r), style, i, options)
    lines.push(`## [${i + 1}]`)
    lines.push(`**As cited:** ${cited}`)
    lines.push('')
    lines.push(`**Corrected:** ${corrected}`)
    if ((r.errors || []).length) {
      const issues = r.errors.map(e => e.error_details || e.error_type).filter(Boolean).join('; ')
      if (issues) lines.push(`\n_Issues: ${issues}_`)
    }
    lines.push('')
  }
  if (n === 0) lines.push('_No corrections to export — every reference verified clean._')
  return lines.join('\n')
}

export function exportDiffAsCsv({ references, style = 'apa', options = null }) {
  const header = ['index', 'status', 'as_cited', 'corrected', 'issues'].join(',')
  const rows = [header]
  for (let i = 0; i < (references || []).length; i++) {
    const r = references[i]
    if (!_refHasCorrection(r)) continue
    const cited = exportReferenceAsStyle(_citedShellForDiff(r), style, i, options)
    const corrected = exportReferenceAsStyle(_correctedShellForDiff(r), style, i, options)
    const issues = (r.errors || []).map(e => e.error_details || e.error_type).filter(Boolean).join(' | ')
    rows.push([i + 1, r.status || '', _csvField(cited), _csvField(corrected), _csvField(issues)].join(','))
  }
  return rows.join('\n')
}

export function exportCorrectedListAsStyle(references, style, options = null) {
  // The "corrected list" is the bibliography rewritten with every accepted
  // verifier suggestion applied — used for the "I trust the fixes, give
  // me the fixed bib" export.
  return (references || [])
    .map((r, i) => exportReferenceAsStyle(
      _refHasCorrection(r) ? { ...r, ..._correctedShellForDiff(r) } : r,
      style,
      i,
      options,
    ))
    .join('\n\n')
}
