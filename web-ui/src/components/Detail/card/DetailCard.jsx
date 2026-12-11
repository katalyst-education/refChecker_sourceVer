import { forwardRef, useRef, useState } from 'react'
import { useDocViewerStore } from '../../../stores/useDocViewerStore'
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

/**
 * Reference card (detail-spec §7–§9): head, title, status banner, cited vs
 * actual, actions, deep-search result, complete suggestion, verification and
 * the About row. \`actions\` comes from useDetailActions().forRow(row).
 */
const DetailCard = forwardRef(function DetailCard({ row, format, actions, lists, canSaveToList, onClose, sheetOpen, onOpenSheet, style }, ref) {
  const [saveOpen, setSaveOpen] = useState(false)
  const saveRef = useRef(null)
  const requestCitation = useDocViewerStore(s => s.requestCitation)
  const { ref: reference, status } = row
  const viewInDocument = (ctx, i) => {
    const sentence = (ctx?.sentence || ctx?.text || '').trim()
    if (!sentence) return
    requestCitation({
      text: [ctx?.before, sentence, ctx?.after].filter(Boolean).join(' ').trim() || sentence,
      citationContext: { sentence, before: ctx?.before, after: ctx?.after },
      label: ctx?.marker || 'Excerpt ' + (i + 1), status,
      refId: String(reference.id ?? row.position), refTitle: reference.title || '',
    })
  }
  const hasSuggestion = ['warning', 'error', 'corrected'].includes(status) || (status === 'verified' && actions.canApply)
  return (
    <article ref={ref} className={'sv-card sv-card--' + status} style={style} aria-labelledby={'sv-card-title-' + row.position}>
      <CardHead row={row} saved={row.listId !== 'automated'} saveRef={saveRef} onClose={onClose}
        onSaveToList={canSaveToList ? () => setSaveOpen(open => !open) : null} />
      {saveOpen && <SaveToListPopover row={row} lists={lists} onMove={actions.on.moveToList}
        onClose={() => setSaveOpen(false)} returnFocus={saveRef} />}
      <h3 id={'sv-card-title-' + row.position} className="sv-card__title">{reference.title || reference.cited_url || 'Untitled reference'}</h3>
      <CardBanner row={row} />
      <CompareRows row={row} />
      <CardActions row={row} canApply={actions.canApply} decision={actions.decision} pending={actions.pending}
        searching={actions.searchState?.kind === 'running'} error={actions.error} on={actions.on} />
      <DeepSearchBlock state={actions.searchState} format={format} on={actions.on} suggestBusy={actions.suggestBusy} />
      {actions.suggestFor && <div className="sv-card__legacy"><SuggestAltPanel suggestFor={actions.suggestFor} onClose={actions.on.closeSuggest} /></div>}
      {hasSuggestion && <SuggestionBox row={row} format={format} />}
      <Verification row={row} onViewInDocument={viewInDocument} />
      {status !== 'unverified' && status !== 'not-checked' && <AboutRow open={sheetOpen} onOpen={onOpenSheet} />}
    </article>
  )
})

export default DetailCard
