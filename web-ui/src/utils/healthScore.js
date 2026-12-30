import { filterIssuesForStyle } from './formatters'
import { buildReferenceSummary, getEffectiveReferenceStatus } from './referenceStatus'

// Citation-health score shown by HealthBadge, derived from the style-aware
// reference summary.
export function computeScore(references, style) {
  const list = Array.isArray(references) ? references : []
  const total = list.length
  if (total === 0) return { score: null, total: 0 }

  // Use the canonical style-aware summary shared with the report card.
  const styleFiltered = list.map((r) => {
    if (!r) return r
    const fe = filterIssuesForStyle(r?.errors, r, style)
    const fw = filterIssuesForStyle(r?.warnings, r, style)
    if (fe === r?.errors && fw === r?.warnings) return r
    return { ...r, errors: fe, warnings: fw }
  })
  const refSummary = buildReferenceSummary({ references: styleFiltered, isComplete: true }).references
  // verified already folds suggestion-only refs in (matches the "Verified" chip).
  const verified = refSummary.verified
  const errors = refSummary.errors
  const warnings = refSummary.warnings
  // Keep this formula identical to backend/export.compute_health.
  const verifyRatio = verified / total
  const cleanRatio = Math.max(0, (total - errors) / total)
  const raw = verifyRatio * 70 + cleanRatio * 30 - (warnings / total) * 5
  const maximum = styleFiltered.some(r => r && getEffectiveReferenceStatus(r, true) === 'unchecked') ? 99 : 100
  const score = Math.max(0, Math.min(maximum, Math.round(raw)))
  return { score, total, verified, errors, warnings }
}
