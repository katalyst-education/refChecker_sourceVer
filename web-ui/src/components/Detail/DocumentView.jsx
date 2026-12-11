import { useLayoutEffect, useRef, useState } from 'react'

const NARROW = '(max-width: 1099px)'

/**
 * Canvas (paper + card beside the selected entry, joined by an 18px
 * connector) and the side panel (§3). On narrow screens the card follows the
 * paper and the side panel follows the canvas.
 */
export default function DocumentView({ paper, card, note, sidePanel, sheet, anchorId, entryRefs, cardKey }) {
  const flow = useRef(null)
  const slot = useRef(null)
  const [layout, setLayout] = useState(null)
  const aside = card || note

  useLayoutEffect(() => {
    if (!aside) return undefined
    const measure = () => {
      const entry = entryRefs.current[anchorId]
      const box = flow.current
      const element = slot.current?.firstElementChild
      if (!entry || !box || !element || window.matchMedia?.(NARROW).matches) { setLayout(null); return }
      const top = box.getBoundingClientRect().top
      const rect = entry.getBoundingClientRect()
      const center = rect.top - top + rect.height / 2
      const height = element.offsetHeight
      const cardTop = Math.max(16, center - Math.min(230, Math.max(24, height - 40)))
      setLayout({ cardTop, lineY: center })
    }
    measure()
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null
    if (observer && slot.current) observer.observe(slot.current)
    if (observer && flow.current) observer.observe(flow.current)
    window.addEventListener('resize', measure)
    return () => { observer?.disconnect(); window.removeEventListener('resize', measure) }
  }, [aside, anchorId, entryRefs, cardKey])

  return (
    <div className="sv-docview">
      <div className="sv-canvas">
        <div ref={flow} className="sv-canvas__flow">
          {paper}
          {aside && (
            <div ref={slot} className="sv-canvas__aside" style={layout ? { marginBlockStart: layout.cardTop - 18 } : undefined}>
              {aside}
              {layout && <span className="sv-connector" aria-hidden="true" style={{ insetBlockStart: layout.lineY - layout.cardTop }} />}
            </div>
          )}
        </div>
      </div>
      {sidePanel}
      {sheet}
    </div>
  )
}
