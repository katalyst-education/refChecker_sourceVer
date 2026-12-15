import { BookmarkIcon } from '../DetailIcons'
import { paperItems } from '../detailModel'
import { FilterLine, GapRow, StillChecking } from './PaperBars'
import PaperBody from './PaperBody'
import PaperEntry from './PaperEntry'

/**
 * Empty paper without a filter. A running check names its live start phase;
 * only a completed check claims that the document has no references. A check
 * stopped by cancel or error says so, and an unknown status stays neutral.
 */
function emptyPaperText(inProgress, phase, checkStatus) {
  if (inProgress) return (phase || 'Starting the check…') + ' References will appear here shortly.'
  if (checkStatus === 'completed') return 'No references were found in this document.'
  if (checkStatus === 'cancelled') return 'The check was cancelled before any references were extracted.'
  if (checkStatus === 'error') return 'The check stopped with an error before any references were extracted.'
  return 'No reference results are available.'
}

/** Points to the card's Save to list button; the icon is decorative because the text names the button. */
function EmptyListHint() {
  return <>No references in this list yet. Add a reference to a list with the <BookmarkIcon size={15} className="sv-paper__empty-icon" /> Save button.</>
}

/**
 * The paper sheet (§4, §6, §14, §16): body excerpt, "References" heading and
 * the bibliography entries of the current view.
 */
export default function Paper({ rows, allRows, view, selectedId, onSelect, format, entryRefs, selectedContextRef, tools, popover,
  inProgress, phase, checkStatus, emphasizedCitationId, removedRow, expandAll, onExpand, listBar, onClearFilter }) {
  const filtered = !!view.status || !!view.listId
  const items = filtered
    ? rows.map(row => ({ type: 'entry', row }))
    : paperItems(rows, { selectedId, expandAll })
  const firstUnchecked = inProgress ? rows.find(row => row.status === 'not-checked') : null
  const lastNumber = rows.at(-1)?.label.sourceNumber
  return (
    <section className="sv-paper" aria-label="Document">
      <PaperBody rows={allRows} selectedId={selectedId} selectedContextRef={selectedContextRef}
        view={view} emphasizedCitationId={emphasizedCitationId} removedRow={removedRow} onSelect={onSelect} />
      <h3 className="sv-paper__heading">References</h3>
      {view.status && <FilterLine status={view.status} shown={rows.length} total={allRows.length} onClear={onClearFilter} />}
      {listBar}
      {rows.length === 0 && <p className="sv-paper__empty">{view.status ? 'No references match this filter.' : view.listId ? <EmptyListHint /> : emptyPaperText(inProgress, phase, checkStatus)}</p>}
      <ol className="sv-paper__entries">
        {items.map(item => {
          if (item.type === 'gap') return <GapRow key={'gap-' + item.rows[0].id} rows={item.rows} onExpand={onExpand} />
          const { row } = item
          return [
            row === firstUnchecked && <StillChecking key="still" from={row.label.sourceNumber} to={lastNumber} />,
            <PaperEntry key={row.id} ref={node => { entryRefs.current[row.id] = node }} row={row} format={format}
              selected={row.id === selectedId} onSelect={onSelect} tools={inProgress ? null : tools}
              popover={row.id === selectedId ? popover : null} />,
          ]
        })}
      </ol>
    </section>
  )
}
