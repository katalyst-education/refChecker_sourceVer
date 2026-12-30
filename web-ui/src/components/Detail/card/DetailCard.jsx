import { forwardRef, useRef, useState } from 'react'
import { SuggestAltPanel } from '../../MainPanel/ReferenceActionsBar'
import AboutRow from './AboutRow'
import CardActions from './CardActions'
import CardBanner from './CardBanner'
import CardHead from './CardHead'
import CompareRows from './CompareRows'
import DeepSearchBlock from './DeepSearchBlock'
import SaveToListPopover from './SaveToListPopover'
import SuggestionBox from './SuggestionBox'
import Verification from './Verification'
import { originalCheckerRow } from '../detailModel'

function OriginalFindings({ row }) {
  const original = originalCheckerRow(row.ref)
  if (!original) return null
  const { errors = [], warnings = [], suggestions = [] } = original.ref
  const details = [...(errors || []), ...(warnings || []), ...(suggestions || [])]
    .map(item => item.error_details || item.warning_details || item.suggestion_details || item.message || item.error_type || item.warning_type)
    .filter(Boolean)
  if (!details.length) return null
  return (
    <details className="sv-card__checker">
      <summary>Original checker findings</summary>
      <ul>{details.map((detail, index) => <li key={index}>{detail}</li>)}</ul>
      <CompareRows row={original} />
    </details>
  )
}

/**
 * Reference card (detail-spec §7–§9): head, title, status banner, cited vs
 * actual, actions, deep-search result, complete suggestion, verification and
 * the About row. \`actions\` comes from useDetailActions().forRow(row).
 */
const DetailCard = forwardRef(function DetailCard({ row, format, actions, lists, canSaveToList, onClose, sheetOpen, onOpenSheet, style }, ref) {
  const [saveOpen, setSaveOpen] = useState(false)
  const saveRef = useRef(null)
  const { ref: reference, status } = row
  const hasSuggestion = ['warning', 'error', 'corrected'].includes(status) || (status === 'verified' && actions.canApply)
  return (
    <article ref={ref} className={'sv-card sv-card--' + status} style={style} aria-labelledby={'sv-card-title-' + row.position}
      onKeyDown={event => {
        // Nested popovers stop or consume their own Escape first.
        if (event.key !== 'Escape' || event.defaultPrevented) return
        event.preventDefault()
        onClose()
      }}>
      <CardHead row={row} saved={row.listId !== 'automated'} saveRef={saveRef} onClose={onClose}
        onSaveToList={canSaveToList ? () => setSaveOpen(open => !open) : null} />
      {saveOpen && <SaveToListPopover row={row} lists={lists} onMove={actions.on.moveToList}
        onClose={() => setSaveOpen(false)} returnFocus={saveRef} />}
      <h3 id={'sv-card-title-' + row.position} className="sv-card__title">{reference.title || reference.cited_url || 'Untitled reference'}</h3>
      <CardBanner row={row} />
      <CompareRows row={row} />
      <OriginalFindings row={row} />
      <CardActions row={row} canApply={actions.canApply} verifiedAuthors={actions.verifiedAuthors} pending={actions.pending}
        searching={actions.searchState?.kind === 'running'} error={actions.error} on={actions.on} />
      <DeepSearchBlock state={actions.searchState} format={format} on={actions.on} suggestBusy={actions.suggestBusy} />
      {actions.suggestFor && <div className="sv-card__legacy"><SuggestAltPanel suggestFor={actions.suggestFor} onClose={actions.on.closeSuggest} /></div>}
      {hasSuggestion && <SuggestionBox row={row} format={format} />}
      <Verification row={row} />
      {status !== 'unverified' && status !== 'not-checked' && <AboutRow open={sheetOpen} onOpen={onOpenSheet} />}
    </article>
  )
})

export default DetailCard
