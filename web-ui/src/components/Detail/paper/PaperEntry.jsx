import { forwardRef, useMemo, useRef } from 'react'
import { EditIcon, TrashCanIcon } from '../DetailIcons'
import { entrySegments, STATUS_LABEL } from '../detailModel'

const Segment = ({ kind, text }) => {
  if (kind === 'suggested') return <span className="sv-suggested">{text}</span>
  if (kind === 'del') return <del className="sv-del">{text}</del>
  if (kind === 'ins') return <ins className="sv-ins">{text}</ins>
  return text
}

/**
 * One bibliography entry of the paper (§4) with its state styling and, when
 * selected, the Edit / Remove tools in the right margin.
 */
const PaperEntry = forwardRef(function PaperEntry({ row, format, selected, onSelect, tools, popover, inlineDetails }, ref) {
  const segments = useMemo(() => entrySegments(row, format), [row, format])
  const editRef = useRef(null)
  const removeRef = useRef(null)
  const progress = row.raw.scan_database_progress
  const checking = row.status === 'not-checked' && row.raw.scan_checking
  const statusId = 'sv-entry-status-' + row.position
  return (
    <li ref={ref} className={'sv-entry sv-entry--' + row.status + (selected ? ' is-selected' : '')} data-ref-id={row.id}>
      <button type="button" className="no-hover-fx sv-entry__text" aria-pressed={selected}
        aria-label={row.label.entry + ' ' + segments.map(segment => segment.text).join('')}
        aria-describedby={statusId} onClick={() => onSelect(row.id)}>
        <span className="sv-entry__number" title={row.label.fallbackHint} data-position-label={row.label.fallbackHint ? '' : undefined}>{row.label.entry}</span>{' '}
        <span className="sv-entry__body">{segments.map((segment, i) => <Segment key={i} {...segment} />)}</span>
      </button>
      <span id={statusId} className={checking ? 'sv-entry__db-progress' : 'sv-visually-hidden'}>
        {checking ? <>
          <span className="sv-dspinner sv-dspinner--11" aria-hidden="true" />
          {progress ? <span>
            {'Checking databases · ' + progress.done + '/' + progress.total + ' observed for this reference'}
            <span className="block">Finished statuses among sources reported so far, not an availability or lookup count.</span>
          </span> : 'Checking…'}
          {row.label.fallbackHint && <span className="sv-visually-hidden">. {row.label.fallbackHint}</span>}
        </> : [STATUS_LABEL[row.status], row.label.fallbackHint].filter(Boolean).join('. ')}
      </span>
      {selected && tools && (
        <div className="sv-entry__tools">
          <button ref={editRef} type="button" className="no-hover-fx sv-entry__tool" aria-label="Edit original text"
            disabled={!tools.onEdit} onClick={() => tools.onEdit?.(row, editRef)}><EditIcon size={15} /></button>
          <button ref={removeRef} type="button" className="no-hover-fx sv-entry__tool sv-entry__tool--danger" aria-label="Remove reference"
            disabled={!tools.onRemove} onClick={() => tools.onRemove?.(row, removeRef)}><TrashCanIcon size={15} /></button>
        </div>
      )}
      {selected && popover}
      {selected && inlineDetails}
    </li>
  )
})

export default PaperEntry
