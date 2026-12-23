import { useEffect, useRef, useState } from 'react'
import useArticleAssistant from '../../hooks/useArticleAssistant'
import { CloseIcon } from './DetailIcons'
import { AskFooter, ChatThread } from './AskPanel'

/**
 * Additional-info sheet (§10): claim, abstract and a chat about the
 * reference. "All details" keeps the full reference card and its tools.
 */
export default function InfoSheet({ row, checkId, onClose, details }) {
  const ref = row.ref
  const e = ref.enrichment || {}
  const assistant = useArticleAssistant({ checkId, reference: ref, active: true })
  const [showDetails, setShowDetails] = useState(false)
  const closeRef = useRef(null)
  useEffect(() => { closeRef.current?.focus() }, [row.id])
  const sources = [e.abstract && 'Abstract from ' + (e.abstract_source || e.source_label || ref.matched_database || 'the matched record'),
    e.tldr && 'Claim from Semantic Scholar'].filter(Boolean).join(' · ')
  return (
    <aside className="sv-sheet" role="dialog" aria-labelledby="sv-sheet-title"
      onKeyDown={event => { if (event.key === 'Escape') onClose() }}>
      <header className="sv-sheet__head">
        <div className="sv-sheet__row">
          <p className="sv-label">{'About ' + row.label.name.toLowerCase()}</p>
          <button ref={closeRef} type="button" className="no-hover-fx sv-card__icon-btn" aria-label="Close additional information" onClick={onClose}>
            <CloseIcon size={14} />
          </button>
        </div>
        <h3 id="sv-sheet-title" className="sv-sheet__title">{ref.title || 'Untitled reference'}</h3>
      </header>
      <div className="sv-sheet__body">
        <h4 className="sv-label sv-sheet__label">Claim <span className="sv-pill">Machine summary</span></h4>
        <p className="sv-sheet__text">{e.tldr || 'No claim is available for this paper.'}</p>
        <h4 className="sv-label sv-sheet__label sv-sheet__label--gap">Abstract</h4>
        <p className="sv-sheet__text">{e.abstract || 'No abstract is available for this paper.'}</p>
        {sources && <p className="sv-helper sv-sheet__source">{sources}</p>}
        <ChatThread assistant={assistant} empty="" />
        <button type="button" className="no-hover-fx sv-toggle sv-toggle--small sv-sheet__details" aria-expanded={showDetails}
          onClick={() => setShowDetails(value => !value)}>{showDetails ? 'Hide all details' : 'Show all details and tools'}</button>
        {showDetails && <div className="sv-sheet__legacy">{details}</div>}
      </div>
      <footer className="sv-sheet__foot">
        {assistant.available ? (
          <AskFooter label="Ask about this reference" placeholder="Ask about this reference…"
            heading={<h4 className="sv-label">Chat about this reference</h4>}
            chips={['Does it support my sentence?', 'Who are the authors?']} assistant={assistant} />
        ) : <p className="sv-helper">There is no text of this reference to chat about.</p>}
      </footer>
    </aside>
  )
}
