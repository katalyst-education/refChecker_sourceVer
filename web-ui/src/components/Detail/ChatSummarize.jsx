import useArticleAssistant from '../../hooks/useArticleAssistant'
import Markdown from '../common/Markdown'
import DetailButton from './DetailButton'
import { AskFooter, ChatThread } from './AskPanel'
import { checkSummaryLines } from './detailModel'

/** "Chat & summarize" tab (§15): Summary panel and Chat panel side by side. */
export default function ChatSummarize({ checkId, rows, counts }) {
  const assistant = useArticleAssistant({ checkId })
  const { sum, runSummary, hasChatModel } = assistant
  const paper = sum.data && sum.data.source !== 'none' ? sum.data.summary : null
  return (
    <div className="sv-chat">
      <section className="sv-chat__panel" aria-labelledby="sv-summary-heading">
        <h3 id="sv-summary-heading" className="sv-chat__head">Summary</h3>
        <div className="sv-chat__body">
          <h4 className="sv-chat__title">Summary of this check</h4>
          <ul className="sv-chat__list">{checkSummaryLines(rows, counts).map(line => <li key={line}>{line}</li>)}</ul>
          <p className="sv-helper">Written from the check results.</p>
          <h4 className="sv-chat__title sv-chat__title--gap">Summary of the paper</h4>
          {paper && <Markdown className="sv-chat__text" text={paper} />}
          {sum.data?.source === 'none' && <p className="sv-chat__text">No document text is available for this check, so it cannot be summarized.</p>}
          {!sum.data && (
            <DetailButton kind="tertiary" width={190} disabled={!hasChatModel || sum.loading} onClick={runSummary}>
              {sum.loading ? 'Summarizing…' : 'Summarize the paper'}
            </DetailButton>
          )}
          {!hasChatModel && <p className="sv-helper">Configure a Chat &amp; Summarize model in Settings to summarize the paper.</p>}
          {sum.error && <p role="alert" className="sv-card__error">{sum.error}</p>}
          {paper && <p className="sv-helper">Written by the language model from the document text.</p>}
        </div>
      </section>
      <section className="sv-chat__panel" aria-labelledby="sv-chat-heading">
        <h3 id="sv-chat-heading" className="sv-chat__head">Chat</h3>
        <div className="sv-chat__body sv-chat__body--chat">
          <ChatThread assistant={assistant} empty="Ask a question about this paper or its references. Answers come from the document text and may be incomplete." />
        </div>
        <div className="sv-chat__foot">
          <AskFooter label="Ask about this paper or its references" placeholder="Ask about this paper or its references…"
            chips={['Which references need my attention?', 'Summarize the paper']} assistant={assistant} />
        </div>
      </section>
    </div>
  )
}
