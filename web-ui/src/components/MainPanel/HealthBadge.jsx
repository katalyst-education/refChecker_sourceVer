import { useEffect, useMemo, useRef, useState } from 'react'
import anime from 'animejs'
import { useStyleStore } from '../../stores/useStyleStore'
import { computeScore } from '../../utils/healthScore'

const prefersReducedMotion = () =>
  typeof window !== 'undefined' && window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * Minimal "Citation health" chip. Live — recomputes on every edit because
 * it's derived from the current `references` prop. Pure CSS, matches the
 * app theme; intentionally NOT an SVG (user feedback: "minimalistic
 * design not svg"). Hover for the per-status breakdown.
 *
 * Style-aware: when the active citation style would suppress some
 * issues (style-conforming author count, NLM venue abbreviations,
 * cosmetic-only differences), those issues are excluded from the
 * error/warning counts so the score moves when the user flips the
 * dropdown. Matches what the Corrections view shows.
 */

function colorFor(score) {
  if (score == null) return 'var(--color-text-muted)'
  if (score >= 90) return '#22c55e'
  if (score >= 70) return '#84cc16'
  if (score >= 50) return '#f59e0b'
  if (score >= 30) return '#f97316'
  return '#ef4444'
}

// The score is text on the tertiary chip: use the AA-safe tag colours of the
// theme (the bright dot colours above stay for the dot only).
function textColorFor(score) {
  if (score == null) return 'var(--color-text-muted)'
  if (score >= 70) return 'var(--sv-tag-green)'
  if (score >= 30) return 'var(--sv-tag-yellow)'
  return 'var(--sv-tag-red)'
}

export default function HealthBadge({ references }) {
  const activeFormat = useStyleStore(s => s.format)
  const stats = useMemo(() => computeScore(references, activeFormat), [references, activeFormat])
  const color = colorFor(stats.score)

  // anime.js count-up: the score ticks from its previous value to the new one
  // when references change (e.g. after "apply all fixes"). Reduced-motion users
  // see the final number immediately. Snapshot kept in a ref to avoid re-anim
  // on unrelated re-renders.
  const [shown, setShown] = useState(stats.score)
  const prev = useRef(stats.score)
  useEffect(() => {
    const target = stats.score
    if (target == null) { setShown(null); prev.current = null; return undefined }
    if (prefersReducedMotion() || prev.current == null) { setShown(target); prev.current = target; return undefined }
    const obj = { v: prev.current }
    const anim = anime({
      targets: obj, v: target, duration: 650, easing: 'easeOutCubic', round: 1,
      update: () => setShown(Math.round(obj.v)),
      complete: () => { prev.current = target },
    })
    return () => anim.pause()
  }, [stats.score])
  const tooltip = stats.total === 0
    ? 'No references checked yet'
    : `${stats.verified || 0} verified · ${stats.warnings || 0} warning${stats.warnings === 1 ? '' : 's'} · ${stats.errors || 0} error${stats.errors === 1 ? '' : 's'} · ${stats.total} total`

  return (
    <span
      title={tooltip}
      className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-xs font-medium"
      style={{
        border: '1px solid var(--color-border)',
        background: 'var(--color-bg-tertiary)',
        color: 'var(--color-text-secondary)',
        lineHeight: 1.4,
      }}
    >
      <span
        className="inline-block rounded-full"
        style={{ width: 6, height: 6, background: color }}
      />
      <span style={{ color: 'var(--color-text-secondary)' }}>Citation health</span>
      <span style={{ color: textColorFor(stats.score), fontWeight: 600 }}>
        {shown == null ? '—' : `${shown}%`}
      </span>
    </span>
  )
}


