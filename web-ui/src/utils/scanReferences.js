import { getEffectiveReferenceStatus, isSourceUnavailableReference } from './referenceStatus'

// Mirrors _USER_CHANGE_FIELDS in backend/refchecker_wrapper.py.
const USER_CHANGE_FIELDS = ['user_verdict', 'review_list', 'review_revision', 'correction_applied', 'manual_edit']

// The running scan checks these rows again: a source did not answer, or the cited page answered
// HTTP 429. It leaves alone what the user changed.
const maybeRechecked = row => !USER_CHANGE_FIELDS.some(field => row?.[field])
  && getEffectiveReferenceStatus(row || {}, true) === 'unverified'
  && (isSourceUnavailableReference(row) || !!row.errors?.some(issue => issue?.http_status === 429))

const byDocumentPosition = (a, b) => (a.index ?? Infinity) - (b.index ?? Infinity)

/**
 * Stored references of a check in document order. A cancelled check keeps its
 * never-checked rows apart from its results so exports and counts stay exact.
 */
export function savedCheckReferences(check) {
  const unchecked = check?.unchecked_references
  if (!unchecked?.length) return check?.results
  return [...(check.results || []), ...unchecked].sort(byDocumentPosition)
}

/**
 * The check after the first result of a reference its cancelled scan never
 * reached: the row joins the results in document order, as the server saves
 * it. Null when the reference is not one of the unchecked rows.
 */
export function withFirstReferenceCheck(check, reference) {
  const unchecked = check?.unchecked_references
  if (!reference?.ref_uid || !unchecked?.some(row => row.ref_uid === reference.ref_uid)) return null
  return {
    ...check,
    results: [...(check.results || []), reference].sort(byDocumentPosition),
    unchecked_references: unchecked.filter(row => row.ref_uid !== reference.ref_uid),
  }
}

// Backend stream positions are one-based; citation labels are not identities.
// A compact history response may put the second finished reference at array slot zero.
export function mergeScanReferences(current, packets) {
  const rows = [...(current || [])]
  const byUid = new Map()
  const legacyPositions = new Map()
  const remember = (row, slot) => {
    if (row.ref_uid) byUid.set(row.ref_uid, slot)
    else if (row.scan_position != null) legacyPositions.set(row.scan_position, slot)
  }
  // Legacy rows carry neither identity nor live position: their array slot is
  // the only safe position, and only for UID-less frames or unfinished rows.
  rows.forEach((row, slot) => (row?.ref_uid || row?.scan_position != null
    ? remember(row, slot) : legacyPositions.set(slot, slot)))
  const unfinished = row => !row?.status || ['pending', 'checking'].includes(row.status)
  for (const { type, data } of packets) {
    const listed = type === 'references_extracted' || type === 'scan_reference_snapshot'
    const refs = listed ? data.references || [] : [data]
    for (const [offset, ref] of refs.entries()) {
      const position = type === 'references_extracted' ? offset : ref.index - 1
      if (!Number.isSafeInteger(position) || position < 0) continue
      let slot = ref.ref_uid ? byUid.get(ref.ref_uid) : legacyPositions.get(position)
      // Permit adopting an explicitly positioned, UID-less unfinished placeholder;
      // never fall back to an arbitrary array slot in compact history results.
      if (slot == null && ref.ref_uid) {
        const legacy = legacyPositions.get(position)
        if (legacy != null && unfinished(rows[legacy])) {
          slot = legacy
          legacyPositions.delete(position)
        }
      }
      const existing = rows[slot]
      if (type === 'checking_reference' && (!existing || !unfinished(existing))) continue
      if (!existing && !listed && !ref.ref_uid) continue
      const status = type === 'checking_reference' ? 'checking'
        : (ref.status || (listed ? 'pending' : 'checked')).toLowerCase()
      const incoming = type === 'checking_reference' ? { status } : { ...ref, status }
      // Reconnecting may be how we first learn an unanswered row was rechecked.
      // Once settled, an older snapshot cannot bring back the provisional row.
      const settlesProvisional = type === 'scan_reference_snapshot' && maybeRechecked(existing)
        && !unfinished(incoming) && status !== 'unchecked' && !isSourceUnavailableReference(incoming)
      const keep = existing && listed && !settlesProvisional && (!unfinished(existing)
        || (existing.status === 'checking' && status === 'pending'))
      const row = { ...existing, ...(keep ? {} : incoming), scan_position: position, index: position }
      const target = slot ?? rows.length
      rows[target] = row
      remember(row, target)
    }
  }
  return rows.sort((a, b) => (a.scan_position ?? Infinity) - (b.scan_position ?? Infinity))
}
