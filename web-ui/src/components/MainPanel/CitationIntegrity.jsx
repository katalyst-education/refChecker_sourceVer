import { useEffect, useState } from 'react'
import Button from '../common/Button'
import { getCitationIntegrity, recheckCitationIntegrity } from '../../utils/api'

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

export default function CitationIntegrity({ checkId, report, canRecheck = true, onRechecked }) {
  const [legacy, setLegacy] = useState(null)
  const [recheck, setRecheck] = useState(null)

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
  const request = recheck?.checkId === checkId ? recheck : null
  const updated = request?.previousReport === report ? request?.data : null
  const result = updated ?? report ?? legacyResult?.data
  if (!result && !legacyResult?.unavailable) return null

  const issues = result?.issues ?? []
  const badge = result?.badge
  const color = badgeColor(result)
  const inconsistent = result?.ordering?.consistent === false || result?.counts?.ordering_inconsistent === 1
  const checking = request?.status === 'pending'
  const status = checking ? 'Re-checking citation numbering…'
    : request?.status === 'saved' ? 'Citation numbering updated.' : null

  async function handleRecheck() {
    setRecheck({ ...request, checkId, status: 'pending', error: null })
    let data
    try {
      ({ data } = await recheckCitationIntegrity(checkId))
    } catch (error) {
      const detail = error.response?.data?.detail
      setRecheck({ ...request, checkId, status: 'error',
        error: typeof detail === 'string' ? detail : 'Could not re-check citation numbering. Try again.' })
      return
    }
    setRecheck({ checkId, previousReport: report, data, status: 'saved' })
    onRechecked?.(data)
  }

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
        {canRecheck && (inconsistent || issues.length > 0) && checkId > 0 && (
          <Button type="button" size="sm" variant="secondary" disabled={checking} onClick={handleRecheck}>
            Re-check
          </Button>
        )}
      </div>
      {inconsistent && (
        <p className="mt-1.5 text-xs" style={{ color: SEVERITY_COLOR.medium }}>
          {result.ordering?.reason || 'Citation numbers should increase the first time each reference is cited.'}
        </p>
      )}
      <p role="status" className={status ? 'mt-1.5 text-xs' : undefined} style={{ color: 'var(--color-text-secondary)' }}>
        {status}
      </p>
      {request?.error && (
        <p role="alert" className="mt-1.5 text-xs" style={{ color: SEVERITY_COLOR.high }}>{request.error}</p>
      )}
      {!result || result.abstained ? (
        <p className="mt-1.5 text-xs" style={{ color: 'var(--color-text-muted)' }}>
          {!result
            ? 'Citation numbering results are unavailable for this saved check.'
            : !result.has_text
              ? 'The paper body is unavailable.'
              : ABSTAIN_MESSAGES[result.abstain_reason] || 'The check could not determine the citation scheme reliably.'}
        </p>
      ) : issues.length === 0 ? !inconsistent && (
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
