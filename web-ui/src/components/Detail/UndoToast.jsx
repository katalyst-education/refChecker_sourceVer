import { CheckmarkIcon, CloseIcon } from './DetailIcons'

/** Dark toast after a removal with Undo (§12). Stays until closed or used. */
export default function UndoToast({ label, title, libraryRemoved, busy, onUndo, onClose }) {
  const undoLabel = libraryRemoved ? 'Undo check removal' : 'Undo'
  return (
    <div className="sv-toast" role="status">
      <CheckmarkIcon size={16} className="sv-toast__icon" />
      <p>{(label.sourceNumber == null ? title || 'Unnumbered reference' : 'Reference ' + label.entry) + ' removed from this check' + (libraryRemoved ? ' and from the reference library.' : '.')}</p>
      <button type="button" className="no-hover-fx sv-toast__undo" disabled={busy} onClick={onUndo}>{busy ? 'Restoring…' : undoLabel}</button>
      <button type="button" className="no-hover-fx sv-toast__close" aria-label="Close notification" onClick={onClose}><CloseIcon size={14} /></button>
    </div>
  )
}
