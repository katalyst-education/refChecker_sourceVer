// Fields transported by the core correction patch and restored by the UI.
export const CORRECTION_FIELDS = [
  'title', 'authors', 'year', 'venue', 'doi', 'arxiv_id', 'url', 'cited_url',
  'volume', 'issue', 'pages', 'article_number', 'edition', 'publisher', 'series', 'isbn', 'host_book', 'chapter',
]

function cloneValue(value) {
  if (Array.isArray(value)) return value.map(cloneValue)
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, cloneValue(item)]))
  }
  return value
}

export function snapshotCorrectionFields(reference, forRequest = false) {
  return Object.fromEntries(CORRECTION_FIELDS.map(field => {
    let value = reference[field]
    if (forRequest && value === undefined) value = field === 'authors' ? [] : null
    return [field, cloneValue(value)]
  }))
}

export function previewCorrection(reference, candidate) {
  const { _pre_correction: previous, ...original } = reference
  const snapshot = previous || cloneValue(original)
  const changes = Object.fromEntries(CORRECTION_FIELDS
    .filter(field => candidate[field] !== undefined && candidate[field] !== null && candidate[field] !== '')
    .map(field => [field, cloneValue(candidate[field])]))
  if ('url' in changes && !('cited_url' in changes)
    && ('cited_url' in reference || 'cited_url' in (reference.cited_metadata || {}))) {
    changes.cited_url = cloneValue(changes.url)
  } else if ('cited_url' in changes && !('url' in changes)) {
    changes.url = cloneValue(changes.cited_url)
  }
  const sourceHost = reference.host_book || reference.cited_metadata?.host_book
  if (sourceHost || changes.host_book) {
    const flatHost = Object.fromEntries(['edition', 'volume', 'publisher', 'series', 'isbn']
      .filter(field => field in changes).map(field => [field, cloneValue(changes[field])]))
    if (changes.host_book || Object.keys(flatHost).length) {
      changes.host_book = { ...(sourceHost || {}), ...flatHost, ...(changes.host_book || {}) }
    }
  }
  if (reference.chapter || reference.cited_metadata?.chapter) {
    changes.chapter = { ...(reference.chapter || reference.cited_metadata.chapter) }
    for (const field of ['title', 'authors', 'pages', 'doi', 'year']) {
      if (field in changes) changes.chapter[field] = cloneValue(changes[field])
    }
  }
  return {
    ...reference,
    ...changes,
    ...(reference.cited_metadata && { cited_metadata: { ...reference.cited_metadata, ...changes } }),
    _pre_correction: snapshot,
  }
}

export function revertCorrectionPreview(reference) {
  if (!reference?._pre_correction) return reference
  return cloneValue(reference._pre_correction)
}

export function reconcileCorrectionResponse(previous, updated, restoring = false) {
  const result = cloneValue(updated)
  if (!restoring && previous?._pre_correction) result._pre_correction = previous._pre_correction
  if (restoring) delete result._pre_correction
  return result
}

// A row position describes the UI, not a citation printed in the source.
export function referenceLabel(ref, position = ref?.index) {
  const sourceNumber = [ref?.extraction_provenance?.entry_number, ref?.entry_number]
    .find(value => /^\d+$/.test(String(value).trim()) && Number.isSafeInteger(Number(value)) && Number(value) > 0) ?? null
  const row = Number.isInteger(position) && position >= 0 ? position + 1 : null
  const effectiveNumber = sourceNumber == null ? row ?? Infinity : Number(sourceNumber)
  const displayNumber = sourceNumber == null ? row : String(sourceNumber).trim()
  const fallbackHint = sourceNumber == null && row != null ? 'List position, not a citation number' : undefined
  const entry = displayNumber == null ? 'Unnumbered reference' : '[' + displayNumber + ']'
  const name = displayNumber == null ? entry : 'Reference ' + entry
  const gridName = displayNumber == null ? entry : 'Reference ' + displayNumber + (fallbackHint ? ' (list position)' : '')
  return { sourceNumber, effectiveNumber, entry, name, grid: displayNumber == null ? '—' : entry, gridName, fallbackHint }
}

// Sort display cells only; ties stay in the original document order.
export function sortReferenceCells(cells) {
  return [...cells].sort((a, b) => a.label.effectiveNumber - b.label.effectiveNumber)
}
