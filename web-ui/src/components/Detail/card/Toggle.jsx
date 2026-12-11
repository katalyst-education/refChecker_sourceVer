import { ChevronDownIcon } from '../DetailIcons'

/** Link-style disclosure: "Show …" / "Hide …" + chevron (§7). */
export default function Toggle({ open, onToggle, show, hide, controls, small = false, chevronWhenClosed = true }) {
  return (
    <button type="button" className={'no-hover-fx sv-toggle' + (small ? ' sv-toggle--small' : '')}
      aria-expanded={open} aria-controls={controls} onClick={onToggle}>
      {open ? hide : show}
      {(open || chevronWhenClosed) && <ChevronDownIcon size={12} className={open ? 'sv-toggle__chev is-open' : 'sv-toggle__chev'} />}
    </button>
  )
}
