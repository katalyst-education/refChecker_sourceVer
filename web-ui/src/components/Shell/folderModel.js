import { describeCheck, summarizeBatch, summarizeCheck } from '../Start/checkSummary'

// Legend order of the My folders design (134:3836); folders hold completed checks only.
export const FOLDER_LEGEND = ['verified', 'corrected', 'warning', 'error', 'unverified']

export const checkTitle = (check) => check.custom_label || check.paper_title || 'Check #' + check.id
export const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many)

/** "Winter term 2026/27 · 6 documents" */
export const folderMeta = (folder) => [folder.term, plural(folder.check_count ?? 0, 'document', 'documents')].filter(Boolean).join(' · ')

// Documents that need attention come first: references that were not found,
// then open questions (most first), then the rest in the order of the API.
const ORDER = { missing: 0, questions: 1, progress: 2, neutral: 3, good: 4 }
function urgency({ summary, description }) {
  if (!summary) return [3, 0]
  if (summary.unverified > 0) return [0, -summary.unverified]
  const questions = summary.errors + summary.warnings
  return questions > 0 ? [1, -questions] : [ORDER[description.tone] ?? 3, 0]
}

/**
 * Rows for the documents of the open folder. The folder API returns only id,
 * status, title and reference count; squares and status text come from the
 * matching Recent-checks entry. A document without such an entry shows its
 * reference count and no result summary.
 */
export function folderDocuments(checks, recent, style) {
  const known = new Map((recent || []).map(item => [item.id, item]))
  return (checks || []).map((check, index) => {
    const item = known.get(check.id)
    const summary = item ? summarizeCheck(item, { style }) : null
    return {
      check, index, summary,
      title: checkTitle(item ? { ...check, ...item } : check),
      totalRefs: summary?.totalRefs || check.total_refs || 0,
      description: summary ? describeCheck(summary) : null,
    }
  }).map(entry => ({ ...entry, urgency: urgency(entry) }))
    .sort((a, b) => a.urgency[0] - b.urgency[0] || a.urgency[1] - b.urgency[1] || a.index - b.index)
}

/** Squares and status of the whole folder; only when every document has a result summary. */
export function folderSummary(documents) {
  if (!documents.length || documents.some(document => !document.summary)) return null
  const summary = summarizeBatch(documents.map(document => document.summary))
  return { summary, description: describeCheck(summary, { batch: true }) }
}
