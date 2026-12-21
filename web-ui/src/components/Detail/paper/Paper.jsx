import { useCallback, useLayoutEffect, useRef } from 'react'
import { failureClassExplanation } from '../../../utils/failureClasses'
import { BookmarkIcon } from '../DetailIcons'
import { paperItems } from '../detailModel'
import { FilterLine, GapRow, StillChecking } from './PaperBars'
import PaperBody from './PaperBody'
import PaperEntry from './PaperEntry'

/**
 * Empty paper without a filter. A running check names its live start phase;
 * only a completed check claims that the document has no references. A check
 * stopped by cancel or error says so (with the stored cause when it is known),
 * and an unknown status stays neutral.
 */
function emptyPaperText(inProgress, phase, checkStatus, failureClass, cancelledBeforeExtraction) {
  if (inProgress) return (phase || 'Starting the check…') + ' References will appear here shortly.'
  if (checkStatus === 'completed') return 'No references were found in this document.'
  if (checkStatus === 'cancelled') {
    return cancelledBeforeExtraction ? 'The check was cancelled before any references were extracted.'
      : 'The check was cancelled before any reference results were saved.'
  }
  if (checkStatus === 'error') {
    const explanation = failureClassExplanation(failureClass)
    return explanation ? 'The check stopped before any references were extracted. ' + explanation
      : 'The check stopped with an error before any references were extracted.'
  }
  return 'No reference results are available.'
}

/** Points to the card's Save to list button; the icon is decorative because the text names the button. */
function EmptyListHint() {
  return <>No references in this list yet. Add a reference to a list with the <BookmarkIcon size={15} className="sv-paper__empty-icon" /> Save button.</>
}

/** A finished check has no stored result for an unchecked row: Edit and Remove would end in 404. */
const UNCHECKED_TOOLS = Object.freeze({ onEdit: undefined, onRemove: undefined })

/**
 * The paper sheet (§4, §6, §14, §16): bibliography and on-demand removed-reference excerpt.
 */
export default function Paper({ rows, allRows, view, selectedId, onSelect, onSelectEntry = onSelect, format, entryRefs, selectedContextRef, tools, popover, inlineDetails,
  inProgress, phase, checkStatus, cancelledBeforeExtraction, failureClass, emphasizedCitationId, removedRow, expandAll, onExpand, listBar, onClearFilter }) {
  const filtered = !!view.status || !!view.listId
  const items = paperItems(rows, { selectedId, expandAll: !inProgress || filtered || expandAll })
  const firstGap = items.find(item => item.type === 'gap')
  const hiddenCount = items.reduce((count, item) => count + (item.type === 'gap' ? item.rows.length : 0), 0)
  const revealFocusId = useRef(null)
  const revealButtonRef = useRef(null)
  const rememberRevealFocus = useCallback(id => { revealFocusId.current = id }, [])
  useLayoutEffect(() => {
    const id = revealFocusId.current
    revealFocusId.current = null
    if (id != null) {
      const revealedEntry = entryRefs.current[id]?.querySelector('.sv-entry__text')
      // A new earlier gap can take over the reveal action before this entry is visible.
      const focusTarget = revealedEntry ?? revealButtonRef.current
      focusTarget?.focus()
    }
  })

  function revealReferences(id) {
    rememberRevealFocus(id)
    onExpand()
  }

  const uncheckedRows = inProgress ? rows.filter(row => row.status === 'not-checked') : []
  const firstUnchecked = uncheckedRows[0]
  return (
    <section className="sv-paper" aria-label="Document">
      {selectedId == null && removedRow && <PaperBody rows={allRows} selectedContextRef={selectedContextRef}
        view={view} emphasizedCitationId={emphasizedCitationId} removedRow={removedRow} onSelect={onSelect} />}
      <h2 className="sv-paper__heading">References</h2>
      {view.status && <FilterLine status={view.status} shown={rows.length} total={allRows.length} onClear={onClearFilter} />}
      {listBar}
      {rows.length === 0 && <p className="sv-paper__empty">{view.status ? 'No references match this filter.' : view.listId ? <EmptyListHint /> : emptyPaperText(inProgress, phase, checkStatus, failureClass, cancelledBeforeExtraction)}</p>}
      <ol className="sv-paper__entries">
        {items.map(item => {
          if (item.type === 'gap') {
            const first = item.rows[0]
            const gapKey = 'gap-' + first.id
            if (item !== firstGap) {
              return <li key={gapKey} className="sv-gap sv-gap--passive">{item.rows.length} references hidden</li>
            }
            return <GapRow key={gapKey} first={first} hiddenCount={hiddenCount}
              revealButtonRef={revealButtonRef} onExpand={revealReferences} onFocusedRemoval={rememberRevealFocus} />
          }
          const { row } = item
          return [
            row === firstUnchecked && <StillChecking key="still" uncheckedRows={uncheckedRows} />,
            <PaperEntry key={row.id} ref={node => { entryRefs.current[row.id] = node }} row={row} format={format}
              selected={row.id === selectedId} onSelect={onSelectEntry} tools={inProgress ? null : row.status === 'not-checked' ? UNCHECKED_TOOLS : tools}
              popover={popover} inlineDetails={inlineDetails} />,
          ]
        })}
      </ol>
    </section>
  )
}
