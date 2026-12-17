import { sortReferenceCells } from '../../utils/correctionFields'
import { STATUS_LABEL, STATUS_ORDER } from './detailModel'

/** Squares by effective number; equal numbers keep document order (§5, §12). */
function ReferenceGrid({ squares, selectedId, dimmed, onSelect, squareRefs, onEscape }) {
  const onKeyDown = event => {
    if (event.key === 'Escape' && !event.defaultPrevented && onEscape?.()) event.preventDefault()
  }
  return (
    <ul className="sv-grid" aria-label="References by status" onKeyDown={onKeyDown}>
      {sortReferenceCells(squares).map(square => (
        <li key={square.key}>
          {square.removed ? (
            <span className="sv-dsquare sv-dsquare--removed" role="img" aria-label={square.label.gridName + ': ' + (square.snapshot.title || 'Untitled') + ' — removed'} title={square.label.fallbackHint}>
              {square.label.grid}</span>
          ) : (
            <button ref={element => { if (squareRefs) squareRefs.current[square.row.id] = element }}
              type="button" className={'no-hover-fx sv-dsquare sv-dsquare--' + square.row.status + (square.row.id === selectedId ? ' is-selected' : '')}
              data-dimmed={dimmed(square.row) || undefined} disabled={dimmed(square.row)} aria-pressed={square.row.id === selectedId}
              aria-label={square.label.gridName + ': ' + (square.row.ref.title || 'Untitled') + ' — ' + STATUS_LABEL[square.row.status]}
              title={square.label.fallbackHint} onClick={() => onSelect(square.row.id)}>
              <span data-position-label={square.label.fallbackHint ? '' : undefined}>{square.label.grid}</span>
            </button>
          )}
        </li>
      ))}
    </ul>
  )
}

/** Legend with counts; a row toggles the single-status filter (§5, §6). */
function Legend({ counts, filter, onFilter, showNotChecked }) {
  const statuses = STATUS_ORDER.filter(status => status !== 'not-checked' || showNotChecked)
  return (
    <div className="sv-dlegend">
      <div className="sv-dlegend__head">
        <h3 className="sv-label">Legend</h3>
        {filter && <button type="button" className="no-hover-fx sv-dlink sv-dlink--12" onClick={() => onFilter(null)}>Show all</button>}
      </div>
      <ul className="sv-dlegend__rows" aria-label="Filter references by status">
        {statuses.map(status => (
          <li key={status}>
            <button type="button" className={'no-hover-fx sv-dlegend__row sv-dlegend__row--' + status
              + (filter === status ? ' is-active' : '') + (filter && filter !== status ? ' is-muted' : '')
              + (counts[status] ? '' : ' is-zero')}
              aria-pressed={filter === status} disabled={!counts[status] && filter !== status}
              onClick={() => onFilter(filter === status ? null : status)}>
              <span className="sv-swatch" aria-hidden="true" />
              <span className="sv-dlegend__label">{STATUS_LABEL[status]}</span>
              <span className="sv-dlegend__count">{counts[status] || 0}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Right panel of the document view: heading, reference grid, legend (§5). */
export default function SidePanel({ heading, filterSummary, squares, selectedId, dimmed, onSelect, squareRefs, onEscape, counts, filter, onFilter, showNotChecked, removed, shownRemovedKey, onShowRemoved, restoreBusy, onRestore }) {
  return (
    <aside className="sv-side" aria-label="References overview">
      <div className="sv-side__inner">
        <h3 className="sv-label">{heading}</h3>
        {filterSummary && <p className="sv-grid__key" role="status">{filterSummary}</p>}
        <ReferenceGrid squares={squares} selectedId={selectedId} dimmed={dimmed} onSelect={onSelect} squareRefs={squareRefs} onEscape={onEscape} />
        {squares.some(square => !square.removed && square.label.sourceNumber == null) && <p className="sv-grid__key">Dotted underline: list position, not a citation number</p>}
        <Legend counts={counts} filter={filter} onFilter={onFilter} showNotChecked={showNotChecked} />
        {removed.length > 0 && (
          <details className="sv-dremoved">
            <summary>{'Removed references (' + removed.length + ')'}</summary>
            <ul>
              {removed.map(({ snapshot, label }) => {
                const name = label.sourceNumber == null ? (snapshot.title || 'unnumbered reference') : 'reference ' + label.entry
                return (
                  <li key={snapshot._stashKey} className="sv-dremoved__item">
                    {onShowRemoved && (
                      <button type="button" className="no-hover-fx sv-dlink sv-dlink--12" aria-pressed={shownRemovedKey === snapshot._stashKey}
                        onClick={() => onShowRemoved(snapshot._stashKey)}>{'Show ' + name + ' in document'}</button>
                    )}
                    <button type="button" className="no-hover-fx sv-dlink sv-dlink--12" disabled={restoreBusy}
                      onClick={() => onRestore(snapshot)}>{'Restore ' + name}</button>
                  </li>
                )
              })}
            </ul>
          </details>
        )}
      </div>
    </aside>
  )
}
