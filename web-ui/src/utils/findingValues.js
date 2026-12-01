// Preserve source names and list boundaries in cited/actual comparisons.
export function formatFindingValue(value) {
  if (value == null) return ''
  if (Array.isArray(value)) return value.map(formatFindingValue).filter(Boolean).join('; ')
  if (typeof value === 'object') {
    const name = value.name || value.literal || value.display_name || value.full_name
    if (name) return formatFindingValue(name)
    const parts = [value.given || value.givenName, value.family || value.familyName]
      .map(formatFindingValue).filter(Boolean)
    if (parts.length) return parts.join(' ')
    if (value.author && typeof value.author === 'object') return formatFindingValue(value.author)
    return Object.keys(value).length ? JSON.stringify(value) : ''
  }
  return String(value).trim()
}

export function findingComparisonValues(item, parsed = {}) {
  const firstValue = values => values.map(formatFindingValue).find(Boolean) || ''
  return {
    cited: firstValue([parsed?.cited, item?.cited_value, item?.author_list_diff?.cited_authors]),
    actual: firstValue([parsed?.actual, item?.actual_value, item?.author_list_diff?.actual_authors]),
  }
}
