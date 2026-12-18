import { useCallback, useId, useLayoutEffect, useRef, useState } from 'react'
import { clampWidth } from './documentWidths'

const KEY_STEP = 8
const LARGE_KEY_STEP = 32
const ariaWidth = (width) => Math.round(width * 100) / 100

export default function DocumentSplitter({ pane, label, range, onResize, onCommit }) {
  const hintId = useId()
  const active = useRef(null)
  const [dragging, setDragging] = useState(false)

  const release = useCallback((pointerId) => {
    const drag = active.current
    if (!drag || pointerId !== drag.pointerId) return false
    active.current = null
    if (drag.handle.hasPointerCapture(pointerId)) drag.handle.releasePointerCapture(pointerId)
    if (drag.changed) onCommit()
    return true
  }, [onCommit])

  useLayoutEffect(() => () => { release(active.current?.pointerId) }, [release])

  const start = (event) => {
    if (event.button !== 0 || !event.isPrimary || active.current) return
    const handle = event.currentTarget
    handle.setPointerCapture(event.pointerId)
    event.preventDefault()
    handle.focus({ preventScroll: true })
    active.current = { handle, pointerId: event.pointerId, x: event.clientX, width: range.now, changed: false }
    setDragging(true)
  }

  const move = ({ pointerId, clientX }) => {
    const drag = active.current
    if (!drag || drag.pointerId !== pointerId) return
    const delta = drag.x - clientX
    if (!delta && !drag.changed) return
    const next = clampWidth(drag.width + delta, range)
    if (next === range.now) return
    drag.changed = true
    onResize(pane, next, false)
  }

  const finish = ({ pointerId }) => {
    if (release(pointerId)) setDragging(false)
  }

  const reset = () => onResize(pane, null)
  const keyResize = (event) => {
    if (event.key === 'Enter') {
      event.preventDefault()
      if (!event.repeat && !active.current) reset()
      return
    }
    const step = event.shiftKey ? LARGE_KEY_STEP : KEY_STEP
    // Both controlled panes are on the right, so a move left makes them wider.
    const steps = { ArrowLeft: range.now + step, ArrowRight: range.now - step, Home: range.min, End: range.max }
    if (!Object.hasOwn(steps, event.key)) return
    event.preventDefault()
    const next = clampWidth(steps[event.key], range)
    if (next !== range.now) onResize(pane, next)
  }

  return (
    <div className={`sv-splitter sv-splitter--${pane}`} role="separator" tabIndex={0} aria-label={label} aria-orientation="vertical"
      aria-describedby={hintId} aria-keyshortcuts="Enter" aria-valuemin={ariaWidth(range.min)} aria-valuemax={ariaWidth(range.max)} aria-valuenow={ariaWidth(range.now)}
      data-dragging={dragging || undefined} onPointerDown={start} onPointerMove={move}
      onPointerUp={finish} onPointerCancel={finish} onLostPointerCapture={finish}
      onDoubleClick={reset} onKeyDown={keyResize}>
      <span className="sv-splitter__hint" id={hintId}>Press Enter to reset width</span>
    </div>
  )
}
