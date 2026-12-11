import { citingPassages } from '../detailModel'

const MAX_PASSAGES = 4

/**
 * Body excerpt of the paper (§4): the citing sentences of the references that
 * need attention (and of the open one), each with its inline citation chip.
 */
export default function PaperBody({ rows, removedCitations, selectedId, emphasizedCitationId, onSelect }) {
  const picked = [...rows.filter(row => row.id === selectedId || ['warning', 'error', 'unverified'].includes(row.status)),
    ...removedCitations.map(row => ({ ...row, removed: true }))].sort((a, b) => a.number - b.number)
  const seen = new Set()
  const passages = []
  for (const row of picked) {
    const ctx = citingPassages(row.ref)[0]
    const sentence = ctx && (ctx.sentence || ctx.text).trim()
    if (!sentence || seen.has(sentence)) continue
    seen.add(sentence)
    passages.push({ row, sentence, marker: ctx.marker || '[' + row.number + ']' })
    if (passages.length === MAX_PASSAGES) break
  }
  if (!passages.length) return null
  return (
    <p className="sv-paper__body">
      {passages.map(({ row, sentence, marker }) => {
        const at = sentence.indexOf(marker)
        const chip = row.removed ? <span className="sv-chip sv-chip--removed">{marker}</span> : (
          <button type="button" className={'no-hover-fx sv-chip sv-chip--' + row.status + (row.id === selectedId || row.id === emphasizedCitationId ? ' is-emphasized' : '')}
            aria-label={'Open reference ' + row.number} onClick={() => onSelect(row.id)}>{marker}</button>
        )
        return (
          <span key={row.id}>
            {at >= 0 ? <>{sentence.slice(0, at)}{chip}{sentence.slice(at + marker.length)}</> : <>{sentence} {chip}</>}
            {' '}
          </span>
        )
      })}
    </p>
  )
}
