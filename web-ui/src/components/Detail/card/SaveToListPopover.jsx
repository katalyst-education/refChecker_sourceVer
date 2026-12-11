import Popover from '../Popover'

/** Bookmark menu: file the reference in one list of this check (§14). */
export default function SaveToListPopover({ row, lists, onMove, onClose, returnFocus }) {
  const move = destination => { onMove(destination); onClose() }
  return (
    <Popover label="Save to list" className="sv-pop--save" onClose={onClose} returnFocus={returnFocus}>
      <p className="sv-pop__title">Save to list</p>
      {lists.length === 0 && <p className="sv-pop__text">No lists yet. Create one with “+” next to the tabs.</p>}
      <ul className="sv-pop__options">
        {lists.map(list => (
          <li key={list.id}>
            <button type="button" className="no-hover-fx sv-pop__option" aria-pressed={row.listId === list.id}
              onClick={() => move(row.listId === list.id ? 'unverified' : list.id)}>{list.name}</button>
          </li>
        ))}
      </ul>
    </Popover>
  )
}
