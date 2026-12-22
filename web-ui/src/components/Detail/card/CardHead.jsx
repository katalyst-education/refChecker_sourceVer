import { BookmarkFilledIcon, BookmarkIcon, CloseIcon } from '../DetailIcons'
import StatusTag from '../StatusTag'

/** "REFERENCE 4 · USED 2× IN THIS PAPER", tag, Save to list, close (§7). */
export default function CardHead({ row, saved, onSaveToList, saveRef, onClose }) {
  const uses = row.uses > 0 ? ' · Used ' + row.uses + '× in this paper' : ''
  return (
    <div className="sv-card__head">
      <p className="sv-card__eyebrow">{row.label.name + uses}</p>
      <StatusTag status={row.status} />
      {row.provisional && <span className="sv-tag sv-tag--provisional">Provisional</span>}
      {onSaveToList && (
        <button ref={saveRef} type="button" className={'no-hover-fx sv-card__icon-btn' + (saved ? ' is-saved' : '')} aria-label="Save to list"
          aria-pressed={saved} onClick={onSaveToList}>
          {saved ? <BookmarkFilledIcon size={15} /> : <BookmarkIcon size={15} />}
        </button>
      )}
      <button type="button" className="no-hover-fx sv-card__icon-btn" aria-label="Close reference card" onClick={onClose}>
        <CloseIcon size={14} />
      </button>
    </div>
  )
}
