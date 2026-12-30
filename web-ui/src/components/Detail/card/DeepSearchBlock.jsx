import { exportReferenceAsStyle } from '../../../utils/formatters'
import { sourceCountText } from '../../../utils/databaseHealth'
import DetailButton from '../DetailButton'
import { CheckmarkIcon, MagicWandIcon } from '../DetailIcons'
import { directSourceFinding } from '../detailModel'

const doiOf = ref => String(ref?.doi || ref?.verified_doi || '').replace(/^https?:\/\/(dx\.)?doi\.org\//i, '')

/**
 * Deep-search result inside the card (§9): running, no better match, better
 * match (Use this record / Keep first match) or stopped.
 */
export default function DeepSearchBlock({ state, format, on, suggestBusy }) {
  if (!state) return null
  const searched = state.total ? sourceCountText(state.total, null, 'searched') : 'All configured databases searched'
  if (state.kind === 'running') {
    return (
      <section className="sv-deep sv-deep--neutral" aria-label="Deep search" aria-live="polite">
        <div className="sv-deep__status">
          <span className="sv-dspinner" aria-hidden="true" />
          <p className="sv-deep__title">{state.cancelling ? 'Stopping deep search…' : 'Deep search running'}</p>
          {!state.cancelling && <button type="button" className="no-hover-fx sv-dlink" onClick={on.cancel}>Cancel</button>}
        </div>
        <p className="sv-deep__text">{state.total ? sourceCountText(state.done, state.total, 'searched') + '.' : 'Searching all configured databases.'}</p>
      </section>
    )
  }
  if (state.kind === 'better') {
    const record = state.reference
    let text
    try { text = exportReferenceAsStyle(record, format, 0) } catch { text = record.title || '' }
    const source = record.matched_database || 'the databases'
    const direct = directSourceFinding(record)
    return (
      <section className="sv-deep sv-deep--success" aria-label="Deep search">
        <div className="sv-deep__status">
          <CheckmarkIcon size={13} />
          <p className="sv-deep__title">Deep search found a verified match</p>
          <button type="button" className="no-hover-fx sv-dlink" onClick={on.deepSearch}>Search again</button>
        </div>
        <p className="sv-deep__text">{searched + '. ' + (direct ? direct.strong + direct.text : source + ' has a record that matches this reference.')}</p>
        <div className="sv-deep__record">
          <p>{text}</p>
          <p className="sv-helper">{'Found in ' + source + (doiOf(record) ? ' · doi.org/' + doiOf(record) : '')}</p>
        </div>
        <div className="sv-card__actions">
          <DetailButton kind="primary" width={96} onClick={on.dismissSearch}>Done</DetailButton>
          <DetailButton kind="tertiary" width={124} className="sv-dbtn--on-white" onClick={on.verifyAgain}>Verify again</DetailButton>
        </div>
        <p className="sv-helper">The search result was already saved to this check. Verify again runs the standard check.</p>
      </section>
    )
  }
  return (
    <section className="sv-deep sv-deep--neutral" aria-label="Deep search">
      <div className="sv-deep__status">
        <CheckmarkIcon size={13} />
        <p className="sv-deep__title">{state.kind === 'stopped' ? 'Deep search stopped' : 'Deep search finished'}</p>
        <button type="button" className="no-hover-fx sv-dlink" onClick={on.deepSearch}>Search again</button>
      </div>
      <p className="sv-deep__text">{state.kind === 'stopped' ? state.message : searched + ', no better match found.'}</p>
      <DetailButton kind="tertiary" icon={MagicWandIcon} width={175} className="sv-dbtn--on-white" disabled={suggestBusy} onClick={on.suggest}>
        {suggestBusy ? 'Asking…' : 'Suggest alternative'}
      </DetailButton>
      <p className="sv-helper">Asks the language model which paper could be meant.</p>
    </section>
  )
}
