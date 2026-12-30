// Mirrors paper_source_problem in src/refchecker/utils/url_utils.py; the
// server refuses the same entries with HTTP 422.
const BARE_ARXIV_ID = /^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?\/\d{7})(?:v\d+)?$/i
const ARXIV_REFERENCE = /arXiv:\s*(?:\d{4}\.\d{4,5}|[a-z-]+\/\d{7})(?!\d)|10\.48550\/arxiv[.:]\d{4}\.\d{4,5}|arxiv\.org\/(?:abs|pdf|html)\/(?:\d{4}\.\d{4,5}|[a-z-]+\/\d{7})/i
const SCHEME = /^([a-z][a-z0-9+.-]*):/i
// The browser URL parser repairs 'http:/host' and 'https:host'; Python's urlparse
// finds no host there, so require the authority marker explicitly.
const HTTP_AUTHORITY = /^https?:\/\//i

/** Why an entry is neither an HTTP(S) URL nor an arXiv ID, or null when it is fine. */
export function paperSourceProblem(entry) {
  const value = entry.trim()
  if (!value) return 'The entry is empty'
  const scheme = SCHEME.exec(value)?.[1].toLowerCase()
  if (scheme === 'http' || scheme === 'https') {
    let host = ''
    try { host = HTTP_AUTHORITY.test(value) ? new URL(value).hostname : '' } catch { /* not parseable: no valid host */ }
    return host ? null : 'The URL has no valid host name'
  }
  if (ARXIV_REFERENCE.test(value) || BARE_ARXIV_ID.test(value)) return null
  return 'Not a URL (http:// or https://) or an arXiv ID'
}

/** Bulk list: trimmed entries to check and the 1-based lines that cannot be checked. */
export function parseBulkSources(text) {
  const sources = []
  const problems = []
  text.split('\n').forEach((raw, index) => {
    const value = raw.trim()
    if (!value) return
    const reason = paperSourceProblem(value)
    if (reason) problems.push({ line: index + 1, value, reason })
    else sources.push(value)
  })
  return { sources, problems }
}

/**
 * Server 422 for a bulk start: detail.invalid indexes the submitted urls
 * (0-based). Maps them back to the 1-based lines of the bulk text; null when
 * the response carries no such list.
 */
export function refusedBulkLines(error, text) {
  const invalid = error?.response?.status === 422 ? error.response.data?.detail?.invalid : null
  if (!Array.isArray(invalid) || !invalid.length) return null
  const lines = []
  text.split('\n').forEach((raw, index) => { if (raw.trim()) lines.push(index + 1) })
  return invalid.map(item => ({ line: lines[item.index] ?? null, value: item.value, reason: item.reason }))
}
