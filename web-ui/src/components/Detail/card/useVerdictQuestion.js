import { useEffect, useId, useRef, useState } from 'react'

/**
 * Keep original asks for the user's verdict before anything is saved; Undo
 * decision reverts it. Shared by the reference card and the Corrections
 * overview: the open question, the running save and where focus goes next.
 *
 * Put `container` and `onKeyDown` on an element around the controls and mark
 * them with data-focus="keep" | "verdict" | "undo".
 */
export default function useVerdictQuestion({ verdict, busy, blocked, onKeep, onUndo }) {
  const [asking, setAsking] = useState(false)
  const [saving, setSaving] = useState(false)
  const promptId = useId()
  const [focusTarget, setFocusTarget] = useState(null)
  const container = useRef(null)
  // Move focus after the re-render: into the prompt, back to Keep original,
  // or onto Undo decision once the chosen verdict has arrived.
  useEffect(() => {
    if (!focusTarget || busy) return
    const target = container.current?.querySelector('[data-focus="' + focusTarget + '"]')
    if (target) {
      target.focus()
      setFocusTarget(null)
    }
  }, [focusTarget, asking, verdict, busy])

  const ask = () => { setAsking(true); setFocusTarget('verdict') }
  const cancel = () => {
    if (saving) return
    setAsking(false)
    setFocusTarget('keep')
  }
  const choose = async value => {
    if (saving || blocked) return
    setSaving(true)
    const saved = await onKeep(value)
    setAsking(false)
    setSaving(false)
    setFocusTarget(saved ? 'undo' : 'keep')
  }
  const undo = async () => {
    if (blocked || saving) return
    const undone = await onUndo()
    setFocusTarget(undone ? 'keep' : 'undo')
  }
  const onKeyDown = event => {
    if (!asking || event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    cancel()
  }

  return { asking, saving, promptId, container, ask, cancel, choose, undo, onKeyDown }
}
