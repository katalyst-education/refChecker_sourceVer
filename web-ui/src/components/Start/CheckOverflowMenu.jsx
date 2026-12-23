import { useEffect, useId, useRef, useState } from 'react'
import * as api from '../../utils/api'
import { AddIcon, BookIcon } from '../Shell/ShellIcons'
import { ArrowRightIcon, ChevronRightIcon, EditIcon, FolderIcon, OverflowMenuHorizontalIcon, RenewIcon, ShareIcon, StopOutlineIcon, TrashCanIcon } from './StartIcons'

const items = (root) => [...(root?.querySelectorAll(':scope > [role="menuitem"]:not([aria-disabled="true"])') || [])]

function moveFocus(event, root) {
  const list = items(root)
  if (!list.length) return false
  const index = list.indexOf(document.activeElement)
  if (event.key === 'ArrowDown') list[(index + 1) % list.length].focus()
  else if (event.key === 'ArrowUp') list[(index - 1 + list.length) % list.length].focus()
  else if (event.key === 'Home') list[0].focus()
  else if (event.key === 'End') list[list.length - 1].focus()
  else return false
  event.preventDefault()
  return true
}

function MenuItem({ icon, children, danger, disabled, title, onSelect, ...rest }) {
  return (
    <button type="button" role="menuitem" tabIndex={-1} className={'no-hover-fx sv-menu__item' + (danger ? ' sv-menu__item--danger' : '')}
      aria-disabled={disabled || undefined} title={title} onClick={(event) => { if (!disabled) onSelect(event) }} {...rest}>
      {icon}<span className="sv-menu__label">{children}</span>
    </button>
  )
}

/**
 * Overflow menu of one Recent-checks row (Figma 151:7326): open, move to
 * folder (submenu with the private folders), share, check again, remove its
 * references from the library, delete.
 */
export default function CheckOverflowMenu({ title, open, onOpenChange, actions }) {
  const [submenu, setSubmenu] = useState(false)
  const [folders, setFolders] = useState(null)
  const [folderError, setFolderError] = useState('')
  const container = useRef(null)
  const trigger = useRef(null)
  const menu = useRef(null)
  const sub = useRef(null)
  const moveItem = useRef(null)
  const menuId = useId()
  const submenuId = useId()

  const close = (focusTrigger = true) => {
    setSubmenu(false)
    onOpenChange(false)
    if (focusTrigger) trigger.current?.focus()
  }

  useEffect(() => {
    if (!open) return undefined
    items(menu.current)[0]?.focus()
    const pointerDown = (event) => { if (!container.current?.contains(event.target)) { setSubmenu(false); onOpenChange(false) } }
    document.addEventListener('pointerdown', pointerDown)
    return () => document.removeEventListener('pointerdown', pointerDown)
  }, [open]) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!submenu) return undefined
    const controller = new AbortController()
    setFolders(null)
    setFolderError('')
    Promise.resolve().then(() => api.getFolders(controller.signal)).then(({ data }) => {
      if (!controller.signal.aborted) setFolders(Array.isArray(data) ? data : [])
    }).catch(() => { if (!controller.signal.aborted) setFolderError('Folders could not be loaded.') })
    return () => controller.abort()
  }, [submenu])

  useEffect(() => {
    // Focus the first folder once the list has loaded (or failed).
    if (submenu && (folders || folderError) && sub.current && !sub.current.contains(document.activeElement)) items(sub.current)[0]?.focus()
  }, [submenu, folders, folderError])

  const run = (action) => () => { close(); action() }
  const openSubmenu = () => { if (actions.move.enabled) setSubmenu(true) }
  const onMenuKey = (event) => {
    if (event.key === 'Escape') { event.preventDefault(); close() }
    else if (event.key === 'Tab') close(false)
    else if (event.key === 'ArrowRight' && document.activeElement === moveItem.current) { event.preventDefault(); openSubmenu() }
    else if (!submenu) moveFocus(event, menu.current)
  }
  const onSubKey = (event) => {
    event.stopPropagation()
    if (event.key === 'Escape' || event.key === 'ArrowLeft') { event.preventDefault(); setSubmenu(false); moveItem.current?.focus() }
    else if (event.key === 'Tab') close(false)
    else moveFocus(event, sub.current)
  }

  return (
    <div className="sv-overflow" ref={container}>
      <button ref={trigger} type="button" className="no-hover-fx sv-overflow__button" aria-label={'More actions for ' + title}
        aria-haspopup="menu" aria-expanded={open} aria-controls={open ? menuId : undefined}
        onClick={() => { setSubmenu(false); onOpenChange(!open) }}>
        <OverflowMenuHorizontalIcon size={18} />
      </button>
      {open && (
        <div className="sv-menu" role="menu" id={menuId} ref={menu} aria-label={'Actions for ' + title} onKeyDown={onMenuKey}>
          <MenuItem icon={<ArrowRightIcon />} onSelect={run(actions.open)}>Open check</MenuItem>
          <MenuItem icon={<FolderIcon />} ref={moveItem} aria-haspopup="menu" aria-expanded={submenu}
            aria-controls={submenu ? submenuId : undefined} disabled={!actions.move.enabled} title={actions.move.reason}
            onSelect={() => setSubmenu((value) => !value)} onMouseEnter={openSubmenu}>
            Move to folder<ChevronRightIcon className="sv-menu__chevron" />
          </MenuItem>
          {actions.share && <MenuItem icon={<ShareIcon />} onSelect={run(actions.share)}>Share results</MenuItem>}
          {actions.recheck && <MenuItem icon={<RenewIcon />} onSelect={run(actions.recheck)}>Check again</MenuItem>}
          {actions.rename && <MenuItem icon={<EditIcon />} onSelect={run(actions.rename)}>Rename</MenuItem>}
          {actions.cancel && <MenuItem icon={<StopOutlineIcon />} onSelect={run(actions.cancel)}>Cancel check</MenuItem>}
          <div className="sv-menu__divider" role="separator" />
          {actions.removeFromLibrary && <MenuItem icon={<BookIcon />} danger onSelect={run(actions.removeFromLibrary)}>Remove references from library</MenuItem>}
          <MenuItem icon={<TrashCanIcon />} danger onSelect={run(actions.delete)}>Delete check</MenuItem>
        </div>
      )}
      {open && submenu && (
        <div className="sv-menu sv-menu--sub" role="menu" id={submenuId} ref={sub} aria-label="Move to folder" onKeyDown={onSubKey}>
            <p className="sv-menu__heading" aria-hidden="true">Move to folder</p>
            {!folders && !folderError && <MenuItem disabled icon={<FolderIcon />} onSelect={() => {}}>Loading folders…</MenuItem>}
            {folderError && <MenuItem disabled icon={<FolderIcon />} onSelect={() => {}}>{folderError}</MenuItem>}
            {folders?.map((folder) => (
              <MenuItem key={folder.id} icon={<FolderIcon />} onSelect={run(() => actions.move.onMove(folder))}
                aria-label={folder.name + ', ' + folder.check_count + (folder.check_count === 1 ? ' check' : ' checks')}>
                <span className="sv-menu__name">{folder.name}</span>
                <span className="sv-menu__count" aria-hidden="true">{folder.check_count}</span>
              </MenuItem>
            ))}
            <div className="sv-menu__divider" role="separator" />
            <MenuItem icon={<AddIcon />} className="no-hover-fx sv-menu__item sv-menu__item--link" onSelect={run(actions.move.onNewFolder)}>New folder…</MenuItem>
          </div>
        )}
    </div>
  )
}
