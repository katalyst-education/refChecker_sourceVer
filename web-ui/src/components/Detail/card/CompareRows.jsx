import { comparisonFor } from '../detailModel'

const Row = ({ label, children }) => (
  <div className="sv-row"><dt>{label}</dt><dd>{children}</dd></div>
)

/** Cited / Actual or Before / Now rows with deleted-name chips (§7, §8). */
export default function CompareRows({ row }) {
  const compare = comparisonFor(row)
  if (!compare) return null
  const [citedLabel, actualLabel] = compare.labels
  let cited = compare.cited
  if (compare.authors) {
    cited = <>{compare.authors.kept.join('; ') + ';'} <del className="sv-del">{compare.authors.removed.join('; ')}</del></>
  } else if (compare.strike) {
    cited = <del className="sv-del">{compare.cited}</del>
  }
  return (
    <dl className="sv-rows">
      {(compare.cited || compare.authors) && <Row label={citedLabel}>{cited}</Row>}
      {compare.link && <Row label="Cited link">
        <a className="sv-card__link" href={compare.link} target="_blank" rel="noopener noreferrer">{compare.link.replace(/^https?:\/\//, '')}</a>
      </Row>}
      {actualLabel && compare.actual && <Row label={actualLabel}><span className="sv-ins-text">{compare.actual}</span></Row>}
    </dl>
  )
}
