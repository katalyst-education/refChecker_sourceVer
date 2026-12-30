import { useEffect, useRef, useState } from 'react'
import { ChevronDownIcon } from '../Shell/ShellIcons'

/** Menu for the whole library: items are { key, label, onSelect, disabled, title, danger, icon }; danger items follow a divider. */
export default function ManageLibraryMenu({ items }) {
  const [open, setOpen] = useState(false)
  const container = useRef(null)
  const button = useRef(null)
  const menu = useRef(null)
  const enabled = () => [...menu.current.querySelectorAll('[role="menuitem"]:not(:disabled)')]

  useEffect(() => {
    if (!open) return undefined
    enabled()[0]?.focus()
    const onDown = event => { if (!container.current?.contains(event.target)) setOpen(false) }
    document.addEventListener('pointerdown', onDown)
    return () => document.removeEventListener('pointerdown', onDown)
  }, [open])

  const close = () => { setOpen(false); button.current?.focus() }
  const onKeyDown = event => {
    const list = enabled()
    const index = list.indexOf(document.activeElement)
    const target = { ArrowDown: (index + 1) % list.length, ArrowUp: (index - 1 + list.length) % list.length, Home: 0, End: list.length - 1 }[event.key]
    if (event.key === 'Tab') setOpen(false)
    else if (event.key === 'Escape') { event.preventDefault(); close() }
    else if (target !== undefined) { event.preventDefault(); list[target]?.focus() }
  }

  return (
    <div className="sv-overflow sv-library__manage" ref={container}>
      <button ref={button} type="button" className="no-hover-fx sv-button sv-button--tertiary" aria-haspopup="menu" aria-expanded={open}
        onClick={() => setOpen(value => !value)}>Manage library<ChevronDownIcon size={16} /></button>
      {open && (
        <div className="sv-menu" role="menu" aria-label="Manage library" ref={menu} onKeyDown={onKeyDown}>
          {items.map(({ key, label, onSelect, disabled, title, danger, icon }) => [
            danger && <div key={key + '-divider'} className="sv-menu__divider" role="separator" />,
            <button key={key} type="button" role="menuitem" tabIndex={-1} disabled={disabled} title={title}
              className={'no-hover-fx sv-menu__item' + (danger ? ' sv-menu__item--danger' : '')} onClick={() => { close(); onSelect() }}>
              {icon}<span className="sv-menu__label">{label}</span>
            </button>,
          ])}
        </div>
      )}
    </div>
  )
}
