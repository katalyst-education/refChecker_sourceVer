import { useState } from 'react'
import DetailButton from './DetailButton'
import { CheckmarkIcon } from './DetailIcons'
import Popover from './Popover'

const authorNames = authors => (Array.isArray(authors) ? authors : authors ? [authors] : [])
  .map(author => typeof author === 'string' ? author : author?.name || [author?.givenName, author?.familyName].filter(Boolean).join(' '))
  .filter(Boolean)

/**
 * Edit the cited metadata of the selected entry and check it again (not
 * drawn in the frames; uses the popover style of §11 and the field of §14).
 */
export default function EditEntryPopover({ row, onSave, onClose, returnFocus }) {
  const cited = row.raw.cited_metadata || row.raw
  const [draft, setDraft] = useState({
    title: cited.title || '', authors: authorNames(cited.authors).join('; '), year: cited.year == null ? '' : String(cited.year),
    venue: cited.venue || cited.journal || '', doi: cited.doi || '',
  })
  const [busy, setBusy] = useState(false)
  const field = (name, label) => (
    <label className="sv-dfield">
      <span className="sv-dfield__label">{label}</span>
      <input className="sv-dfield__input" value={draft[name]} disabled={busy}
        onChange={event => setDraft(current => ({ ...current, [name]: event.target.value }))} />
    </label>
  )
  const save = async event => {
    event.preventDefault()
    setBusy(true)
    try {
      const result = await onSave(row, {
        title: draft.title.trim(), venue: draft.venue.trim(), doi: draft.doi.trim(),
        authors: draft.authors.split(';').map(name => name.trim()).filter(Boolean), year: draft.year.trim() || null,
      })
      if (result) onClose()
    } finally { setBusy(false) }
  }
  return (
    <Popover label="Edit original text" className="sv-pop--edit" onClose={onClose} returnFocus={returnFocus}>
      <form onSubmit={save}>
        <p className="sv-pop__title">{'Edit ' + (row.label.sourceNumber == null ? row.label.entry.toLowerCase() : 'reference ' + row.label.entry)}</p>
        <p className="sv-pop__text">Correct what the extraction read from your document. The reference is checked again with these values.</p>
        {field('title', 'Title')}
        {field('authors', 'Authors (separated by ;)')}
        {field('year', 'Year')}
        {field('venue', 'Venue')}
        {field('doi', 'DOI')}
        <div className="sv-pop__actions">
          <DetailButton kind="tertiary" width={76} disabled={busy} onClick={() => { onClose(); returnFocus?.current?.focus() }}>Cancel</DetailButton>
          <DetailButton kind="primary" type="submit" icon={CheckmarkIcon} width={150} disabled={busy}>{busy ? 'Checking…' : 'Save and check'}</DetailButton>
        </div>
      </form>
    </Popover>
  )
}
