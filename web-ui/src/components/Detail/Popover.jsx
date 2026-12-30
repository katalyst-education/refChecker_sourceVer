import { useEffect, useRef } from 'react'

/**
 * Non-modal popover (detail-spec §11, §14): white, 1px #8d8d8d border, menu
 * shadow, no scrim. Escape and a click outside close it; focus moves into it
 * on open and back to the opener (\`returnFocus\`) on close.
 */
export default function Popover({ label, className = '', style, onClose, returnFocus, children }) {
  const ref = useRef(null)
  useEffect(() => {
    const node = ref.current
    const first = node?.querySelector('input, button:not([disabled]), [href]')
    first?.focus()
    const onDown = event => { if (node && !node.contains(event.target)) onClose() }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [onClose])
  const close = () => {
    onClose()
    returnFocus?.current?.focus()
  }
  return (
    <div ref={ref} role="dialog" aria-label={label} className={'sv-pop ' + className} style={style}
      onKeyDown={event => { if (event.key === 'Escape') { event.stopPropagation(); close() } }}>
      {children}
    </div>
  )
}
