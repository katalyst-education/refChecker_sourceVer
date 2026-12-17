import { useEffect, useState } from 'react'
import { getCitationIntegrity } from '../../utils/api'

const SUCCESS_COLOR = 'var(--citation-numbering-success)'

// Text colours from the theme (AA on the secondary panel and the tertiary
// badge fill in light and dark); the colour stored with the report is ignored.
const SEVERITY_COLOR = {
  high: 'var(--sv-tag-red)',
  medium: 'var(--sv-tag-yellow)',
  low: 'var(--color-text-secondary)',
}
const MUTED_COLOR = 'var(--color-text-muted)'

function badgeColor(result) {
  if (!result || result.abstained) return MUTED_COLOR
  const issues = result.issues ?? []
  if (issues.length === 0) return SUCCESS_COLOR
  const worst = ['high', 'medium', 'low'].find(severity => issues.some(issue => issue.severity === severity))
  return SEVERITY_COLOR[worst] ?? MUTED_COLOR
}

const ABSTAIN_MESSAGES = {
  'author-year style has no numeric sequence': 'The paper uses author–year citations.',
  'mixed citation schemes': 'The check detected multiple citation styles and did not assess the numbering.',
  'no recognizable scheme': 'The check could not identify a consistent citation scheme.',
  'too few resolved markers': 'Too few inline citation markers to check the numbering reliably.',
  'reference list likely incomplete': 'The reference list appears incomplete relative to the inline citations.',
  'too few resolved alpha-key markers': 'Too few alphabetic citation keys (e.g. [Knu97]) to check reliably.',
  'alpha-key reference list not derivable': 'Checking alphabetic citation keys requires author and year data for the references.',
  'alpha-key reference list likely incomplete': 'The reference list appears incomplete relative to the alphabetic citation keys.',
  'body too short': 'The paper body is too short to check reliably.',
  'empty input': 'The check needs both paper text and extracted references.',
}

function orderingLabel(ordering) {
  if (!ordering || ordering.convention === 'ambiguous') return null
  if (ordering.convention === 'alphabetical') return 'Order: by author surname'
  if (ordering.convention === 'reverse-appearance') return 'Order: reverse appearance'
  return ordering.consistent ? 'Order: by first appearance' : 'Numbering differs from order of appearance'
}

export default function CitationIntegrity({ checkId, report }) {
  const [legacy, setLegacy] = useState(null)

  useEffect(() => {
    // Older saved checks have an explicit null; live history rows omit the field.
    if (report !== null || !checkId || checkId <= 0) return
    let active = true
    getCitationIntegrity(checkId).then(
      ({ data }) => { if (active) setLegacy({ checkId, data }) },
      () => { if (active) setLegacy({ checkId, unavailable: true }) },
    )
    return () => { active = false }
  }, [checkId, report])

  const legacyResult = legacy?.checkId === checkId ? legacy : null
  const result = report ?? legacyResult?.data
  if (!result && !legacyResult?.unavailable) return null

  const issues = result?.issues ?? []
  const badge = result?.badge
  const color = badgeColor(result)
  const order = result?.abstained ? null : orderingLabel(result?.ordering)

  return (
    <section aria-label="Citation numbering" className="mb-3 rounded-lg border p-3 text-sm"
      style={{ background: 'var(--color-bg-secondary)', borderColor: 'var(--color-border)' }}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="font-semibold">Citation numbering</h3>
        {badge && (
          <span className="rounded-lg border px-2 py-0.5 text-xs font-semibold"
            style={{ color, borderColor: color, background: 'var(--color-bg-tertiary)' }}>
            {badge.label}
          </span>
        )}
        {result?.scheme && !result.abstained && (
          <span className="text-xs" style={{ color: 'var(--color-text-muted)' }}>Scheme: {result.scheme}</span>
        )}
        {order && (
          <span className="text-xs" title={result.ordering.reason}
            style={{ color: result.ordering.consistent === false ? SEVERITY_COLOR.medium : MUTED_COLOR }}>
            {order}
          </span>
        )}
      </div>
      {!result || result.abstained ? (
        <p className="mt-1.5 text-xs" style={{ color: 'var(--color-text-muted)' }}>
          {!result
            ? 'Citation numbering results are unavailable for this saved check.'
            : !result.has_text
              ? 'The paper body is unavailable.'
              : ABSTAIN_MESSAGES[result.abstain_reason] || 'The check could not determine the citation scheme reliably.'}
        </p>
      ) : issues.length === 0 ? (
        <p className="mt-1.5 text-xs" style={{ color: SUCCESS_COLOR }}>
          No numbering issues found across {result.counts?.total_markers ?? 0} inline citations.
        </p>
      ) : (
        <ul className="mt-2 max-h-80 space-y-1.5 overflow-y-auto">
          {issues.map((issue, index) => (
            <li key={index} className="flex items-start gap-2 text-xs">
              <span className="flex-none font-bold" style={{ color: SEVERITY_COLOR[issue.severity] }}>
                {issue.marker || issue.type}
              </span>
              <span style={{ color: 'var(--color-text-secondary)' }}>{issue.detail}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
