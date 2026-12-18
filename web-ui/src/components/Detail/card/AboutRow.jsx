import { ChevronRightIcon, InformationFilledIcon } from '../DetailIcons'

/** "About this paper" row that opens the additional-info sheet (§7, §10). */
export default function AboutRow({ open, onOpen }) {
  return (
    <button type="button" className={'no-hover-fx sv-about' + (open ? ' is-open' : '')} aria-expanded={open} onClick={onOpen}>
      <InformationFilledIcon size={18} className="sv-about__icon" />
      <span className="sv-about__title">About this paper</span>
      <span className="sv-about__hint">Abstract, claim and chat</span>
      <ChevronRightIcon size={16} />
    </button>
  )
}
