import { useCallback, useLayoutEffect, useRef, useState } from 'react'
import DocumentSplitter from './DocumentSplitter'
import { DEFAULT_LEGEND_WIDTH, documentWidths, readDocumentWidths, saveDocumentWidths } from './documentWidths'

function useDocumentBudget(view, flow, narrow) {
  const [budget, setBudget] = useState(null)
  useLayoutEffect(() => {
    if (narrow) return undefined
    const workspace = view.current
    const canvasFlow = flow.current
    const measure = () => {
      const styles = getComputedStyle(canvasFlow)
      const gap = parseFloat(styles.columnGap) || 0
      const padding = (parseFloat(styles.paddingInlineStart) || 0) + (parseFloat(styles.paddingInlineEnd) || 0)
      const available = workspace.getBoundingClientRect().width - padding - gap
      setBudget(previous => previous?.available === available && previous.gap === gap ? previous : { available, gap })
    }
    measure()
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null
    observer?.observe(workspace)
    window.addEventListener('resize', measure)
    return () => { observer?.disconnect(); window.removeEventListener('resize', measure) }
  }, [flow, narrow, view])
  return narrow || !budget || budget.available <= 0 ? null : budget
}

/**
 * Canvas (paper + details beside the selected entry, joined by an 18px
 * connector) and the side panel (§3). On narrow screens the paper slots the
 * details into the selected entry and the side panel follows the canvas.
 */
export default function DocumentView({ paper, card, note, sidePanel, sheet, anchorId, entryRefs, cardKey, narrow }) {
  const view = useRef(null)
  const flow = useRef(null)
  const budget = useDocumentBudget(view, flow, narrow)
  const [preferences, setPreferences] = useState(readDocumentWidths)
  const latestPreferences = useRef(preferences)
  const widths = budget && documentWidths(budget.available, preferences, budget.gap)
  const commitWidths = useCallback(() => saveDocumentWidths(latestPreferences.current), [])
  const resizePane = (pane, width, commit = true) => {
    latestPreferences.current = { ...latestPreferences.current, [pane]: width }
    setPreferences(latestPreferences.current)
    if (commit) commitWidths()
  }
  const paneStyle = widths ? {
    '--sv-card-width': preferences.card == null && widths.legend.now === DEFAULT_LEGEND_WIDTH ? undefined : `${widths.card.now}px`,
    '--sv-legend-width': `${widths.legend.now}px`,
  } : undefined
  const slot = useRef(null)
  const [layout, setLayout] = useState(null)
  const aside = card || note

  useLayoutEffect(() => {
    if (!aside || narrow) return undefined
    const measure = () => {
      const entry = entryRefs.current[anchorId]
      const box = flow.current
      const element = slot.current?.firstElementChild
      if (!entry || !box || !element) { setLayout(null); return }
      // Details = citing passages stacked above the card (or editor); a note is its own card.
      const card = element.classList.contains('sv-detail-slot') ? element.lastElementChild : element
      const top = box.getBoundingClientRect().top
      const rect = entry.getBoundingClientRect()
      const center = rect.top - top + rect.height / 2
      const lead = Math.min(230, Math.max(24, element.offsetHeight - 40))
      // Long passages must not push the card below the row: the connector
      // always meets the card at least 24px below its top edge.
      const cardOffset = card === element ? 0 : card.offsetTop
      const cardTop = Math.max(16, Math.min(center - lead + cardOffset, center - 24) - cardOffset)
      setLayout(previous => previous?.cardTop === cardTop && previous.lineY === center ? previous : { cardTop, lineY: center })
    }
    measure()
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(measure) : null
    for (const element of [flow.current, flow.current?.firstElementChild, slot.current?.firstElementChild]) {
      if (observer && element) observer.observe(element)
    }
    window.addEventListener('resize', measure)
    return () => { observer?.disconnect(); window.removeEventListener('resize', measure) }
  }, [aside, anchorId, entryRefs, cardKey, narrow])

  return (
    <div ref={view} className="sv-docview" style={paneStyle}>
      <div className="sv-canvas">
        <div ref={flow} className="sv-canvas__flow">
          {paper}
          {aside && (
            <div ref={slot} className="sv-canvas__aside" style={layout ? { marginBlockStart: layout.cardTop - 18 } : undefined}>
              {aside}
              {layout && <span className="sv-connector" aria-hidden="true" style={{ insetBlockStart: layout.lineY - layout.cardTop }} />}
            </div>
          )}
          {widths && <DocumentSplitter pane="card" label="Resize document and change card" range={widths.card}
            onResize={resizePane} onCommit={commitWidths} />}
        </div>
      </div>
      {sidePanel}
      {widths && <DocumentSplitter pane="legend" label="Resize canvas and references overview" range={widths.legend}
        onResize={resizePane} onCommit={commitWidths} />}
      {sheet}
    </div>
  )
}
