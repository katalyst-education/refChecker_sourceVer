// Pure helpers for the Reference library.
import { formatAuthors as formatAuthorList, hasEtAlSentinel, normalizeAuthors } from '../../utils/formatters'

const number = (value) => Number(value || 0).toLocaleString('en-US')

export const PAGE_SIZE = 25
export const STATUS_FILTERS = [
  { id: 'all', label: 'All' },
  { id: 'verified', label: 'Verified' },
  { id: 'unverified', label: 'Unverified' },
]

// Presentation only: the API authorizes each deletion against the shared cache.
export const canDeleteLibraryReferences = ({ isLoading, authRequired, localModeConfirmed, user }) => (
  !isLoading && (authRequired ? user?.is_admin === true : localModeConfirmed === true)
)

export const references = (count) => number(count) + (count === 1 ? ' reference' : ' references')
const staying = (kept) => number(kept) + (kept === 1 ? ' stays because it was' : ' stay because they were') + ' also seen in other checks'

export const skippedLegacyRows = (skipped) => number(skipped)
  + (skipped === 1 ? ' library entry is' : ' library entries are')
  + ' left unchanged because older checks cannot be matched with certainty.'

/** What removing one check from the library is going to do: rows only it contained go, the others count one check less. */
export function checkRemovalPreview({ removed, kept, skipped }) {
  if (!removed && !kept) return skipped ? 'No confirmed references will be removed.' : 'The library has no references from this check.'
  const going = (removed ? references(removed) : 'No reference') + ' will be removed. '
  if (!kept) return going + (removed === 1 ? 'It was not seen in another check.' : 'None of them was seen in another check.')
  return going + staying(kept) + '; ' + (kept === 1 ? 'its' : 'their') + ' “Seen” count goes down.'
}

/** The same after the fact, with the numbers the server reports. */
export const checkRemovalNotice = ({ removed, kept, skipped }, title) => (
  'Removed ' + references(removed) + ' of “' + title + '” from the reference library.'
  + (kept ? ' ' + staying(kept) + '.' : '') + (skipped ? ' ' + skippedLegacyRows(skipped) : '')
)

const countNames = (names) => {
  const counts = new Map()
  for (const name of names) counts.set(name, (counts.get(name) || 0) + 1)
  return counts
}

/** Use the same distinguishing name in the filter and the removal confirmation. */
export function checkOptions(checks) {
  const titles = countNames(checks.map(check => check.title))
  const names = checks.map(({ id, title, timestamp }) => {
    const ran = new Date(String(timestamp).replace(' ', 'T') + 'Z') // stored as UTC
    const when = titles.get(title) > 1 && !Number.isNaN(ran.getTime())
      ? ran.toLocaleString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''
    return { id, plain: title, when, name: when ? title + ' (' + when + ')' : title }
  })
  const nameCounts = countNames(names.map(check => check.name))
  return names.map(({ id, plain, when, name }) => {
    const number = nameCounts.get(name) > 1 ? 'Check #' + id : ''
    // The closed list cuts off the end of a long name, so what tells the checks apart comes first.
    return { id, title: name + (number && ' · ' + number), label: 'From: ' + [number, when, plain].filter(Boolean).join(' · ') }
  })
}

/** The library knows two states: the stored verdict is "verified", or it is not. */
export const isVerified = (item) => item?.status === 'verified'

/** The stored verdict when it says more than the two library states (e.g. "warning", "error"). */
export const storedVerdict = (item) => {
  const verdict = String(item?.status || '').trim()
  return verdict && verdict !== 'verified' && verdict !== 'unverified' ? verdict : ''
}

/** Authors arrive as a JSON array string or as plain text; at most three names are shown. A shortened list reads as in the check. */
export function formatAuthors(raw) {
  if (!raw) return ''
  let authors = raw
  if (typeof raw === 'string' && raw.trim().startsWith('[')) {
    try { authors = JSON.parse(raw) } catch { return raw }
  }
  if (!Array.isArray(authors)) return String(authors)
  const names = normalizeAuthors(authors)
  if (names.length > 3) return names.slice(0, 3).join(', ') + ' et al.'
  return hasEtAlSentinel(authors) ? formatAuthorList(authors) : names.join(', ')
}

/** Why an unverified row names no record, in the words of its card in the check. */
function missingRecordReason(item) {
  if (item.matched_db || !['unverified', 'error', 'warning'].includes(item.status)) return ''
  if (item.source_unavailable) return 'Source unavailable'
  if (item.page_unreadable) return 'Could not verify'
  return item.status === 'warning' ? '' : 'no record found'
}

/** "Authors · year · venue", and for an unverified row why it names no record. */
export function referenceMeta(item) {
  return [formatAuthors(item.authors), item.year, item.venue, missingRecordReason(item)].filter(Boolean).join(' · ')
}

/** Outbound link of a row: DOI, then arXiv, then the verified URL. No search-engine guess. */
export function externalUrl(item) {
  if (item.doi) return 'https://doi.org/' + String(item.doi).replace(/^https?:\/\/(dx\.)?doi\.org\//i, '')
  if (item.arxiv_id) return 'https://arxiv.org/abs/' + item.arxiv_id
  if (/^https?:\/\//i.test(item.verified_url || '')) return item.verified_url
  return null
}

/** Fallback for rows without an identifier: a title search, labelled as a search in the UI. */
export const searchUrl = (item) => item.title ? 'https://www.semanticscholar.org/search?q=' + encodeURIComponent(item.title) : null

/** "1–25 of 1,284 references" and "Page 1 of 52" for the current result set. */
export function pageSummary({ offset, shown, matched, pageSize = PAGE_SIZE }) {
  const pages = Math.max(1, Math.ceil(matched / pageSize))
  const page = Math.min(pages, Math.floor(offset / pageSize) + 1)
  const range = shown ? number(offset + 1) + '–' + number(offset + shown) : '0'
  return {
    range: range + ' of ' + number(matched) + (matched === 1 ? ' reference' : ' references'),
    page: 'Page ' + number(page) + ' of ' + number(pages),
    hasPrevious: offset > 0,
    hasNext: offset + shown < matched,
  }
}

export const formatCount = number
