import { useState } from 'react'
import DetailButton from './DetailButton'
import { AddIcon, CheckmarkIcon, TrashCanIcon } from './DetailIcons'
import Popover from './Popover'

const COPY = {
  create: { title: 'New list', submit: 'Create list', width: 128, icon: AddIcon,
    text: 'A list collects references of this check that you want to keep together, for example the ones you want to look up yourself.' },
  rename: { title: 'Rename list', submit: 'Save name', width: 128, icon: CheckmarkIcon, text: null },
  delete: { title: 'Delete list', submit: 'Delete list', width: 128, icon: TrashCanIcon, text: null },
}

/** New list (§14) and the undrawn Rename / Delete list popovers in the same style. */
export default function ListNamePopover({ action, list, busy, error, onSubmit, onClose, returnFocus, className = '' }) {
  const copy = COPY[action]
  const [name, setName] = useState(action === 'rename' ? list.name : '')
  const submit = event => {
    event.preventDefault()
    if (action === 'delete' || name.trim()) onSubmit(name)
  }
  return (
    <Popover label={copy.title} className={'sv-pop--list ' + className} onClose={onClose} returnFocus={returnFocus}>
      <form onSubmit={submit} aria-busy={busy}>
        <p className="sv-pop__title">{copy.title}</p>
        {copy.text && <p className="sv-pop__text">{copy.text}</p>}
        {action === 'delete'
          ? <p className="sv-pop__text">{'Delete “' + list.name + '”? Its references stay in this check and leave the list.'}</p>
          : (
            <label className="sv-dfield">
              <span className="sv-dfield__label">List name</span>
              <input className="sv-dfield__input" value={name} maxLength={80} disabled={busy}
                onChange={event => setName(event.target.value)} />
            </label>
          )}
        {error && <p role="alert" className="sv-card__error">{error}</p>}
        <div className="sv-pop__actions">
          <DetailButton kind="tertiary" width={76} disabled={busy} onClick={() => { onClose(); returnFocus?.current?.focus() }}>Cancel</DetailButton>
          <DetailButton kind={action === 'delete' ? 'danger' : 'primary'} type="submit" icon={copy.icon} width={copy.width}
            disabled={busy || (action !== 'delete' && !name.trim())}>{copy.submit}</DetailButton>
        </div>
      </form>
    </Popover>
  )
}
