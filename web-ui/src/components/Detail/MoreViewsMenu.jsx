import { useEffect, useRef, useState } from 'react'
import { OverflowMenuVerticalIcon } from './DetailIcons'

/**
 * Overflow menu for the views the frames do not draw (corrections overview,
 * the original document, the classic reference list and the check details).
 */
export default function MoreViewsMenu({ views, onOpen, button }) {
  const [open, setOpen] = useState(false)
  const menu = useRef(null)
  useEffect(() => {
    if (!open) return
    menu.current?.querySelector('[role="menuitem"]')?.focus()
    const onDown = event => {
      if (!menu.current?.contains(event.target) && !button.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open, button])
  const close = () => { setOpen(false); button.current?.focus() }
  const onKeyDown = event => {
    const items = [...menu.current.querySelectorAll('[role="menuitem"]')]
    const index = items.indexOf(document.activeElement)
    if (event.key === 'Escape') close()
    else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      items[(index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length]?.focus()
    }
  }
  return (
    <div className="sv-more">
      <button ref={button} type="button" className="no-hover-fx sv-more__btn" aria-label="More views" aria-haspopup="menu"
        aria-expanded={open} onClick={() => setOpen(value => !value)}>
        <OverflowMenuVerticalIcon size={16} />
      </button>
      {open && (
        <ul ref={menu} role="menu" aria-label="More views" className="sv-more__menu" onKeyDown={onKeyDown}>
          {views.map(view => (
            <li key={view.key} role="none">
              <button type="button" role="menuitem" className="no-hover-fx sv-more__item" tabIndex={-1}
                onClick={() => { setOpen(false); onOpen(view.key) }}>{view.label}</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
