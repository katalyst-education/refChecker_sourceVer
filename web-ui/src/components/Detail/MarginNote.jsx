import { MagicWandIcon } from './DetailIcons'
import { bannerFor } from './detailModel'

/** In-progress margin note instead of the card (§16); opens the card. */
export default function MarginNote({ row, onOpen }) {
  const { text } = bannerFor(row)
  return (
    <button type="button" className={'no-hover-fx sv-note sv-note--' + row.status} onClick={() => onOpen(row.id)}>
      <span className="sv-note__head"><MagicWandIcon size={14} /> Suggested correction</span>
      <span className="sv-note__text">{(text || bannerFor(row).strong).trim()}</span>
    </button>
  )
}
