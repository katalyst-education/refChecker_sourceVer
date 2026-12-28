import { useLayoutEffect, useRef, useState } from 'react'
import { sortReferenceCells } from '../../utils/correctionFields'
import { STATUS_LABEL, STATUS_ORDER } from './detailModel'

/** Squares in the first rendered row = the grid's current column count. */
function columnCount(list) {
  const items = [...list.children]
  const top = items[0]?.getBoundingClientRect().top
  const columns = items.findIndex(item => item.getBoundingClientRect().top !== top)
  return columns > 0 ? columns : Math.max(1, items.length)
}

const STEPS = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: 'up', ArrowDown: 'down' }

/**
 * Squares by effective number; equal numbers keep document order (§5, §12).
 * One tab stop (roving tabindex): the last focused square, else the selected
 * one, else the first. Arrow keys move focus by the visual column layout,
 * Home/End jump to the ends; squares dimmed by a filter or removed are skipped.
 */
function ReferenceGrid({ squares, selectedId, dimmed, onSelect, squareRefs, onEscape }) {
  const listRef = useRef(null)
  const buttons = useRef({})
  const [activeKey, setActiveKey] = useState(null)
  const sorted = sortReferenceCells(squares)
  const focusable = square => !!square && !square.removed && !dimmed(square.row)
  const tabKey = [activeKey, selectedId].find(key => focusable(sorted.find(square => square.key === key)))
    ?? sorted.find(focusable)?.key

  // A long grid scrolls by itself; scrollIntoView would also move the page.
  useLayoutEffect(() => {
    const list = listRef.current
    const square = buttons.current[selectedId]
    if (!square || list.scrollHeight <= list.clientHeight) return
    const frame = list.getBoundingClientRect()
    const { top, bottom } = square.getBoundingClientRect()
    if (top < frame.top) list.scrollTop -= frame.top - top
    else if (bottom > frame.bottom) list.scrollTop += bottom - frame.bottom
  }, [selectedId])

  const move = (event, from) => {
    let target = null
    if (event.key === 'Home') target = sorted.findIndex(focusable)
    else if (event.key === 'End') target = sorted.length - 1 - [...sorted].reverse().findIndex(focusable)
    if (event.key === 'End' && target === sorted.length) target = null
    else {
      const step = STEPS[event.key]
      const columns = columnCount(listRef.current)
      const delta = step === 'up' ? -columns : step === 'down' ? columns : step
      for (let index = from + delta; index >= 0 && index < sorted.length; index += delta) {
        if (focusable(sorted[index])) { target = index; break }
      }
    }
    event.preventDefault()
    if (target == null || target < 0) return
    const key = sorted[target].key
    setActiveKey(key)
    buttons.current[key]?.focus()
  }
  const onKeyDown = event => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return
    if (event.key === 'Escape') {
      if (onEscape?.()) event.preventDefault()
      return
    }
    const from = sorted.findIndex(square => !square.removed && buttons.current[square.key] === event.target)
    if (from >= 0 && (event.key in STEPS || event.key === 'Home' || event.key === 'End')) move(event, from)
  }
  return (
    <ul ref={listRef} className="sv-grid" aria-label="References by status" onKeyDown={onKeyDown}>
      {sorted.map(square => (
        <li key={square.key}>
          {square.removed ? (
            <span className="sv-dsquare sv-dsquare--removed" role="img" aria-label={square.label.gridName + ': ' + (square.snapshot.title || 'Untitled') + ' — removed'} title={square.label.fallbackHint}>
              {square.label.grid}</span>
          ) : (
            <button ref={element => {
              buttons.current[square.key] = element
              if (squareRefs) squareRefs.current[square.row.id] = element
            }}
              type="button" tabIndex={square.key === tabKey ? 0 : -1} onFocus={() => setActiveKey(square.key)} className={'no-hover-fx sv-dsquare sv-dsquare--' + square.row.status + (square.row.id === selectedId ? ' is-selected' : '')}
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
        <h2 className="sv-label">Legend</h2>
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
export default function SidePanel({ heading, filterSummary, squares, selectedId, dimmed, onSelect, squareRefs, onEscape, counts, filter, onFilter, showNotChecked, removed, shownRemovedKey, onShowRemoved, restoreBusy, onRestore, files }) {
  return (
    <aside className="sv-side" aria-label="References overview">
      <div className="sv-side__inner">
        <h2 className="sv-label">{heading}</h2>
        {filterSummary && <p className="sv-grid__key" role="status">{filterSummary}</p>}
        <ReferenceGrid squares={squares} selectedId={selectedId} dimmed={dimmed} onSelect={onSelect} squareRefs={squareRefs} onEscape={onEscape} />
        {squares.some(square => !square.removed && square.label.sourceNumber == null) && <p className="sv-grid__key">Dotted underline: list position, not a citation number</p>}
        <Legend counts={counts} filter={filter} onFilter={onFilter} showNotChecked={showNotChecked} />
        {files}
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
