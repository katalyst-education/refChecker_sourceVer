import { plural } from '../../utils/formatters'
import { breakdownRows, busiestDay, formatDayLabel, formatMinutes, num, pct, per100, pickLabelIndices, windowLabel } from './statisticsModel'

/** One number tile: label, large value and an optional note. */
export function Tile({ label, value, sub }) {
  return (
    <div className="sv-stats__tile">
      <div className="sv-stats__tile-label">{label}</div>
      <div className="sv-stats__tile-value">{value}</div>
      {sub && <div className="sv-stats__tile-sub">{sub}</div>}
    </div>
  )
}

const CHART = { width: 438, plot: 150, axis: 22, gap: 2 }

/** Bar with rounded top corners only (radius 2), standing on the baseline. */
function barPath(x, width, height) {
  const top = CHART.plot - height
  const r = Math.min(2, width / 2, height)
  return 'M' + x + ',' + CHART.plot + 'V' + (top + r) + 'Q' + x + ',' + top + ' ' + (x + r) + ',' + top
    + 'H' + (x + width - r) + 'Q' + (x + width) + ',' + top + ' ' + (x + width) + ',' + (top + r) + 'V' + CHART.plot + 'Z'
}

/**
 * Inline SVG bar chart (Figma 153:11953): one bar per day, date labels below
 * the baseline. The project has no chart library and this panel is not worth
 * adding one for.
 */
function DailyChart({ daily }) {
  const slot = CHART.width / daily.length
  // Long windows have less than a few pixels per day: drop the gap so bars never overlap.
  const gap = slot >= 4 ? CHART.gap : 0
  const barWidth = slot - gap
  const max = Math.max(...daily.map((d) => d.checks), 1)
  const labelIndices = new Set(pickLabelIndices(daily.length))
  return (
    <svg viewBox={'0 0 ' + CHART.width + ' ' + (CHART.plot + CHART.axis)} className="sv-stats__chart" role="img" aria-label="Checks per day">
      {daily.map((d, i) => {
        const height = Math.max((d.checks / max) * (CHART.plot - 4), d.checks > 0 ? 2 : 0)
        if (!height) return null
        return (
          <path key={d.day || i} className="sv-stats__bar" d={barPath(i * slot + gap / 2, barWidth, height)}>
            <title>{d.day + ': ' + d.checks + ' ' + plural(d.checks, 'check') + ', ' + d.references_checked + ' ' + plural(d.references_checked, 'ref')}</title>
          </path>
        )
      })}
      <line className="sv-stats__baseline" x1={0} y1={CHART.plot + 0.5} x2={CHART.width} y2={CHART.plot + 0.5} />
      {daily.map((d, i) => {
        if (!labelIndices.has(i)) return null
        const isFirst = i === 0
        const isLast = i === daily.length - 1
        return (
          <text key={'label-' + (d.day || i)} className="sv-stats__axis" x={isFirst ? 0 : isLast ? CHART.width : i * slot + slot / 2}
            y={CHART.plot + 17} textAnchor={isFirst ? 'start' : isLast ? 'end' : 'middle'}>{formatDayLabel(d.day)}</text>
        )
      })}
    </svg>
  )
}

/** Titled list of horizontal share bars (label, bar, percent). */
function Breakdown({ title, kind, rows }) {
  const list = breakdownRows(kind, rows)
  return (
    <section>
      <h3 className="sv-stats__panel-title">{title}</h3>
      {!list.length && <p className="sv-stats__none">No data in this window.</p>}
      {!!list.length && (
        <ul className="sv-stats__shares">
          {list.map(row => (
            <li key={row.key} className="sv-stats__share" title={num(row.count) + ' ' + plural(row.count, 'check')}>
              <span className="sv-stats__share-label">{row.label}</span>
              <span className="sv-stats__track" aria-hidden="true"><span className="sv-stats__fill" style={{ inlineSize: row.percent + '%' }} /></span>
              <span className="sv-stats__share-value">{row.percent}%</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

/** Overview tab (Figma 153:10994): seven tiles, checks per day and four breakdowns. */
export default function StatisticsOverview({ overview }) {
  if (!overview) return null
  const t = overview.totals || {}
  const daily = overview.daily || []
  const top = busiestDay(daily)
  const breakdowns = overview.breakdowns || {}
  return (
    <div>
      <div className="sv-stats__tiles">
        <Tile label="Users" value={num(t.active_users)} sub={num(t.total_users) + ' registered'} />
        <Tile label="Checks" value={num(t.checks)} sub={num(t.distinct_papers) + ' distinct papers'} />
        <Tile label="References" value={num(t.references_checked)} sub={t.avg_references_per_check ? Math.round(t.avg_references_per_check) + ' per check' : null} />
        <Tile label="Verified" value={num(t.references_verified)} sub={pct(t.verified_rate)} />
        <Tile label="Errors" value={num(t.errors)} sub={per100(t.errors, t.references_checked)} />
        <Tile label="Warnings" value={num(t.warnings)} sub={per100(t.warnings, t.references_checked)} />
        <Tile label="Avg duration" value={formatMinutes(t.avg_duration_ms)} sub="minutes per check" />
      </div>
      <div className="sv-stats__panels">
        <section className="sv-stats__panel">
          <h3 className="sv-stats__panel-title"><span>Checks per day</span><span>, {windowLabel(overview.window_days)}</span></h3>
          {daily.length ? <DailyChart daily={daily} /> : <p className="sv-stats__none">No activity in this window.</p>}
          {top && <p className="sv-stats__caption">Highest day: {num(top.checks)} {plural(top.checks, 'check')} ({formatDayLabel(top.day)})</p>}
        </section>
        <div className="sv-stats__panel">
          <Breakdown title="Source of the document" kind="source_types" rows={breakdowns.source_types} />
          <Breakdown title="How references were extracted" kind="extraction_methods" rows={breakdowns.extraction_methods} />
        </div>
        <div className="sv-stats__panel">
          <Breakdown title="Models used" kind="models" rows={breakdowns.models} />
          <Breakdown title="Why checks failed" kind="failure_classes" rows={breakdowns.failure_classes} />
        </div>
      </div>
    </div>
  )
}
