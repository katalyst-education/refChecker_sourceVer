import { useEffect, useId, useState } from 'react'
import * as api from '../../utils/api'
import { ChevronDownIcon } from '../Shell/ShellIcons'

/** "Add to folder" row (Figma 150:6152): optional private-folder destination for new checks. */
export default function FolderTarget({ value, onChange, lockedFolder, disabled }) {
  const id = useId()
  const [folders, setFolders] = useState([])
  useEffect(() => {
    if (lockedFolder) return undefined
    const controller = new AbortController()
    Promise.resolve().then(() => api.getFolders(controller.signal))
      .then(({ data }) => { if (!controller.signal.aborted && Array.isArray(data)) setFolders(data) })
      .catch(() => { /* destination stays optional */ })
    return () => controller.abort()
  }, [lockedFolder])
  const options = lockedFolder ? [lockedFolder] : folders
  return (
    <div className="sv-folder-target">
      <label htmlFor={id} className="sv-folder-target__label">Add to folder</label>
      <span className="sv-select">
        <select id={id} className="no-hover-fx" value={lockedFolder ? lockedFolder.id : value ?? ''} disabled={disabled || !!lockedFolder}
          onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}>
          {!lockedFolder && <option value="">No folder</option>}
          {options.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
        </select>
        <ChevronDownIcon size={16} className="sv-select__chevron" />
      </span>
      <span className="sv-folder-target__hint">{lockedFolder ? 'only completed checks are added' : 'optional'}</span>
    </div>
  )
}
