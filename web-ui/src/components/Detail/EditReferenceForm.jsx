import { useEffect, useId, useRef } from 'react'
import DetailButton from './DetailButton'
import { CheckmarkIcon, CloseIcon } from './DetailIcons'

/** Edit the cited metadata in place of the selected reference's detail card. */
export default function EditReferenceForm({ row, draft, busy, error, formRef, onChange, onSave, onClose, verifying }) {
  const headingId = useId()
  const firstField = useRef(null)
  useEffect(() => { firstField.current?.focus() }, [])

  const field = (name, label) => (
    <label className="sv-dfield">
      <span className="sv-dfield__label">{label}</span>
      <input ref={name === 'title' ? firstField : null} className="sv-dfield__input" value={draft[name]} readOnly={busy}
        onChange={event => onChange(name, event.target.value)} />
    </label>
  )
  return (
    <form ref={formRef} className={'sv-card sv-card--' + row.status + ' sv-edit'} aria-labelledby={headingId}
      aria-busy={busy} onSubmit={event => { event.preventDefault(); onSave() }} onKeyDown={event => {
        if (event.key !== 'Escape') return
        event.stopPropagation()
        if (!busy) onClose()
      }}>
      <div className="sv-card__head">
        <h3 id={headingId} className="sv-edit__title">{'Edit reference ' + row.label.entry}</h3>
        <button type="button" className="no-hover-fx sv-card__icon-btn" aria-label="Close reference editor"
          disabled={busy} onClick={() => onClose()}><CloseIcon size={14} /></button>
      </div>
      <p className="sv-edit__text">Correct what the extraction read from your document. The reference is checked again with these values.</p>
      {field('title', 'Title')}
      {field('authors', 'Authors (separated by ;)')}
      {field('year', 'Year')}
      {field('venue', 'Venue')}
      {field('doi', 'DOI')}
      {error && <p className="sv-card__error" role="alert">{error}</p>}
      <div className="sv-edit__actions">
        <DetailButton kind="tertiary" width={76} disabled={busy} onClick={() => onClose()}>Cancel</DetailButton>
        <DetailButton kind="primary" type="submit" icon={CheckmarkIcon} width={160} disabled={busy || verifying}>
          {busy ? 'Checking…' : 'Save and check'}
        </DetailButton>
      </div>
    </form>
  )
}
