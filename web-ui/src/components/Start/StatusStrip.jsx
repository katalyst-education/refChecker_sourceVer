import { STRIP_LABELS, STRIP_STATUSES, scaleCounts } from './checkSummary'

/** One 8px square per reference, in design order (error → not checked). */
export default function StatusStrip({ counts }) {
  const total = STRIP_STATUSES.reduce((sum, key) => sum + counts[key], 0)
  if (!total) return <div className="sv-strip sv-strip--empty" aria-hidden="true" />
  const { counts: shown, scaled } = scaleCounts(counts)
  const label = total + (total === 1 ? ' reference: ' : ' references: ')
    + STRIP_STATUSES.filter(key => counts[key]).map(key => counts[key] + ' ' + STRIP_LABELS[key].toLowerCase()).join(', ')
    + (scaled ? ' (squares scaled)' : '')
  return (
    <div className="sv-strip" role="img" aria-label={label} title={scaled ? 'Scaled: each square stands for several references' : undefined}>
      {STRIP_STATUSES.flatMap(key => Array.from({ length: shown[key] }, (_, index) => (
        <span key={key + index} className={'sv-square sv-square--' + key} data-status={key} />
      )))}
    </div>
  )
}

/** Legend of the squares; pages without running checks pass the statuses they can show. */
export function StatusLegend({ statuses = STRIP_STATUSES }) {
  return (
    <div className="sv-legend">
      <span>Each square is one reference:</span>
      {statuses.map(key => (
        <span key={key} className="sv-legend__item"><span className={'sv-square sv-square--' + key} aria-hidden="true" />{STRIP_LABELS[key]}</span>
      ))}
    </div>
  )
}
