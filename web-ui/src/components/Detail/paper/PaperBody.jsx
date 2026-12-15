import { useEffect, useRef, useState } from 'react'
import { INITIAL_CONTEXTS, citingPassages, contextMarker, contextReference } from '../detailModel'

function CitationSentence({ row, context, selected, emphasized, onSelect }) {
  const sentence = (context.sentence || context.text).trim()
  const marker = contextMarker(row, context)
  const at = marker ? sentence.indexOf(marker) : -1
  if (at < 0) return <span className={selected ? 'sv-paper__context-selected' : undefined}>{sentence}</span>
  return (
    <span className={selected && !row.removed ? 'sv-paper__context-selected' : undefined}>
      {sentence.slice(0, at)}
      {row.removed
        // A removed reference has no entry or card to open: a plain grey chip.
        ? <span className="sv-chip sv-chip--removed">{marker}</span>
        : (
          <button type="button"
            className={'no-hover-fx sv-chip sv-chip--' + row.status + (selected || emphasized ? ' is-emphasized' : '')}
            aria-label={'Open ' + row.label.gridName.toLowerCase()} onClick={() => onSelect(row.id)}>{marker}</button>
        )}
      {sentence.slice(at + marker.length)}
    </span>
  )
}

/** Muted neighbour sentence; missing or blank neighbours (older checks, LLM contexts) are left out. */
function neighbour(text, key) {
  const trimmed = (text || '').trim()
  return trimmed ? <span key={key} className="sv-paper__context-neighbour">{trimmed}</span> : null
}

const spaced = parts => parts.filter(Boolean).flatMap((part, index) => (index ? [' ', part] : [part]))

/** Remounted per reference (keyed by id), which resets "Show more". */
function ReferenceContexts({ row, selected, emphasized, contextRef, onSelect }) {
  const [expanded, setExpanded] = useState(false)
  const firstRevealed = useRef(null)
  const contexts = citingPassages(row.ref)
  const shown = expanded ? contexts : contexts.slice(0, INITIAL_CONTEXTS)
  const hidden = contexts.length - shown.length
  // "Show more" disappears once clicked; move focus to the first context it revealed.
  useEffect(() => {
    if (expanded) firstRevealed.current?.focus()
  }, [expanded])
  const name = row.label.gridName.toLowerCase()
  return (
    <div className={'sv-paper__body' + (row.removed ? ' sv-paper__body--removed' : '')} ref={selected ? contextRef : null}>
      <ol className="sv-paper__contexts" aria-label={'In-text citations of ' + (row.removed ? 'removed ' : '') + name}>
        {shown.map((context, index) => (
          <li key={index} className="sv-paper__context"
            {...(index === INITIAL_CONTEXTS && { ref: firstRevealed, tabIndex: -1 })}>
            {spaced([
              neighbour(context.before, 'before'),
              <CitationSentence key="sentence" row={row} context={context} selected={selected} emphasized={emphasized} onSelect={onSelect} />,
              neighbour(context.after, 'after'),
            ])}
          </li>
        ))}
      </ol>
      {hidden > 0 && (
        <button type="button" className="no-hover-fx sv-paper__contexts-more" onClick={() => setExpanded(true)}>
          {'Show more (' + hidden + ')'}
        </button>
      )}
    </div>
  )
}

/**
 * Body excerpt: where one reference is cited in the text — a removed reference
 * chosen in the side panel, the selected one, or a default (while a check runs,
 * the margin-note reference first).
 */
export default function PaperBody({ rows, selectedId, selectedContextRef, view, emphasizedCitationId, removedRow, onSelect }) {
  const row = removedRow || contextReference(rows, selectedId, view, emphasizedCitationId)
  if (!row || !citingPassages(row.ref).length) return null
  return (
    <ReferenceContexts key={row.id} row={row} selected={!!removedRow || row.id === selectedId} emphasized={row.id === emphasizedCitationId}
      contextRef={selectedContextRef} onSelect={onSelect} />
  )
}
