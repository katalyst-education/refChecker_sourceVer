import { useState } from 'react'
import DetailButton from './DetailButton'
import { TrashCanIcon } from './DetailIcons'
import Popover from './Popover'

/** "Remove reference [4]?" next to the trash tool (§11). */
export default function RemovePopover({ row, onRemove, onClose, returnFocus, canDeleteFromLibrary }) {
  const [busy, setBusy] = useState(false)
  const remove = async () => {
    setBusy(true)
    try { await onRemove(row) } finally { setBusy(false) }
  }
  const label = 'Remove reference ' + row.label.entry + '?'
  return (
    <Popover label={label} className="sv-pop--remove" onClose={onClose} returnFocus={returnFocus}>
      <p className="sv-pop__title">{label}</p>
      <p className="sv-pop__text">
        This removes the reference from this check{canDeleteFromLibrary ? ' and, if found, from the reference library' : ''}. The text of your document is not changed.
      </p>
      <div className="sv-pop__actions">
        <DetailButton kind="tertiary" width={76} onClick={() => { onClose(); returnFocus?.current?.focus() }} disabled={busy}>Cancel</DetailButton>
        <DetailButton kind="danger" icon={TrashCanIcon} width="max-content" onClick={remove} disabled={busy}>{busy ? 'Removing…' : 'Remove'}</DetailButton>
      </div>
    </Popover>
  )
}
