import { citingPassages, contextMarker, matchesView } from '../detailModel'

const MAX_PASSAGES = 4
const ATTENTION = new Set(['warning', 'error', 'unverified'])

function excerptPassages(rows, removedCitations, selectedId, view) {
  const candidates = rows.filter(row => matchesView(row, view) && (row.id === selectedId || ATTENTION.has(row.status)))
  const removed = view.status || view.listId ? [] : removedCitations.map(row => ({ ...row, removed: true }))
  const picked = [...candidates, ...removed].sort((a, b) => a.position - b.position)
  const bySentence = new Map()
  for (const row of picked) {
    const context = citingPassages(row.ref)[0]
    if (!context) continue
    const sentence = (context.sentence || context.text).trim()
    // The selected reference owns a shared sentence, without printing it twice.
    if (!bySentence.has(sentence) || row.id === selectedId) {
      bySentence.set(sentence, { row, sentence, marker: contextMarker(row, context) })
    }
  }
  const passages = [...bySentence.values()]
  const selectedIndex = passages.findIndex(({ row }) => row.id === selectedId)
  return selectedIndex < MAX_PASSAGES ? passages.slice(0, MAX_PASSAGES)
    : [...passages.slice(0, MAX_PASSAGES - 1), passages[selectedIndex]]
}

/** Body excerpt: evidence for flagged entries and the active reference. */
export default function PaperBody({ rows, removedCitations, selectedId, selectedContextRef, view, emphasizedCitationId, onSelect }) {
  const passages = excerptPassages(rows, removedCitations, selectedId, view)
  if (!passages.length) return null
  return (
    <p className="sv-paper__body">
      {passages.map(({ row, sentence, marker }) => {
        const selected = row.id === selectedId
        const interactive = marker && !row.removed
        const at = marker ? sentence.indexOf(marker) : -1
        const chip = row.removed ? <span className="sv-chip sv-chip--removed">{marker}</span> : (
          <button type="button"
            className={'no-hover-fx sv-chip sv-chip--' + row.status + (selected || row.id === emphasizedCitationId ? ' is-emphasized' : '')}
            aria-label={'Open ' + row.label.gridName.toLowerCase()} onClick={() => onSelect(row.id)}>{marker}</button>
        )
        return (
          <span key={sentence} ref={selected ? selectedContextRef : null}
            className={selected && !interactive ? 'sv-paper__context-selected' : undefined}>
            {at >= 0 && (interactive || row.removed)
              ? <>{sentence.slice(0, at)}{chip}{sentence.slice(at + marker.length)}</>
              : sentence}
            {' '}
          </span>
        )
      })}
    </p>
  )
}
