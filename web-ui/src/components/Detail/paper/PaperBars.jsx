import { useCallback } from 'react'
import { CloseIcon, ListIcon } from '../DetailIcons'
import { STATUS_LABEL } from '../detailModel'

/** "Showing 2 of 36 references" + status chip + Show all (§6). */
export function FilterLine({ status, shown, total, onClear }) {
  return (
    <div className="sv-filterline" role="status">
      <span>{'Showing ' + shown + ' of ' + total + ' references'}</span>
      <span className={'sv-filterchip sv-filterchip--' + status}>
        <span className="sv-swatch sv-swatch--8" aria-hidden="true" />
        {STATUS_LABEL[status]}
        <button type="button" className="no-hover-fx sv-filterchip__clear" aria-label={'Clear the ' + STATUS_LABEL[status] + ' filter'} onClick={onClear}>
          <CloseIcon size={11} />
        </button>
      </span>
      <span className="sv-spacer" />
      <button type="button" className="no-hover-fx sv-dlink" onClick={onClear}>Show all</button>
    </div>
  )
}

/** "List Further checks · 3 of 36 references" + Rename / Delete list (§14). */
export function ListBar({ list, count, total, onRename, onDelete, renameRef, deleteRef }) {
  return (
    <div className="sv-listbar">
      <ListIcon size={13} />
      <span>List <strong>{list.name}</strong>{' · ' + count + ' of ' + total + ' references'}</span>
      <span className="sv-spacer" />
      <button ref={renameRef} type="button" className="no-hover-fx sv-dlink" onClick={onRename}>Rename</button>
      <button ref={deleteRef} type="button" className="no-hover-fx sv-dlink" onClick={onDelete}>Delete list</button>
    </div>
  )
}

function stillCheckingText(uncheckedRows) {
  const first = uncheckedRows[0]
  const from = first.label.sourceNumber
  if (uncheckedRows.length === 1) {
    return (from == null ? 'One reference' : 'Reference ' + from) + ' is still being checked'
  }

  // A range must be continuous both in the bibliography and in its printed numbering.
  const continuous = from != null && uncheckedRows.every((row, i) =>
    row.position === first.position + i && row.label.sourceNumber != null
    && Number(row.label.sourceNumber) === Number(from) + i)
  if (!continuous) return 'The remaining references are still being checked'
  const to = uncheckedRows.at(-1).label.sourceNumber
  return 'References ' + from + ' to ' + to + ' are still being checked'
}

/**
 * Dashed row before the first unchecked entry while the check runs (§16). It
 * explains the per-row "n/m observed" once, outside the live region.
 */
export function StillChecking({ uncheckedRows }) {
  const observing = uncheckedRows.some(row => row.raw.scan_checking && row.raw.scan_database_progress)
  return (
    <li className="sv-stillchecking">
      <div role="status"><span className="sv-dspinner sv-dspinner--11" aria-hidden="true" />
        {stillCheckingText(uncheckedRows)}</div>
      {observing && <p className="sv-helper">“Observed” shows how many of the sources that reported progress for this reference have finished. It is not an availability or lookup count.</p>}
    </li>
  )
}

/** Reveals all omitted entries and continues at this gap. */
export function GapRow({ first: { id, label: { gridName } }, hiddenCount, revealButtonRef, onExpand, onFocusedRemoval }) {
  const label = 'Show ' + hiddenCount + ' more references'
  const buttonRef = useCallback(button => {
    revealButtonRef.current = button
    return () => {
      // Completion or live compaction can remove the focused button without a click.
      if (button.ownerDocument.activeElement === button) onFocusedRemoval(id)
      if (revealButtonRef.current === button) revealButtonRef.current = null
    }
  }, [id, onFocusedRemoval, revealButtonRef])
  return (
    <li className="sv-gap">
      <button ref={buttonRef} type="button" className="no-hover-fx sv-dlink sv-gap__btn" onClick={() => onExpand(id)}
        aria-label={label + '; go to ' + gridName}>{label}</button>
    </li>
  )
}
