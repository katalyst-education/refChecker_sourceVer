import { useId } from 'react'
import Markdown from '../common/Markdown'
import { useSettingsStore } from '../../stores/useSettingsStore'

/** Suggested-question chips + ask field (§10 footer, §15 chat footer). */
export function AskFooter({ label, chips, placeholder, assistant, heading = null }) {
  const id = useId()
  const openSettings = useSettingsStore(s => s.openSettings)
  const { hasChatModel, input, setInput, sendChat, chat } = assistant
  const submit = event => {
    event.preventDefault()
    sendChat()
  }
  return (
    <div className="sv-ask">
      {heading}
      {!hasChatModel && (
        <p className="sv-helper sv-ask__nomodel">No Chat &amp; Summarize model is configured yet.{' '}
          <button type="button" className="no-hover-fx sv-dlink" onClick={() => openSettings('LLM')}>Configure one in Settings</button>
        </p>
      )}
      <ul className="sv-ask__chips" aria-label="Suggested questions">
        {chips.map(chip => (
          <li key={chip}><button type="button" className="no-hover-fx sv-ask__chip" disabled={!hasChatModel || chat.loading}
            onClick={() => sendChat(chip)}>{chip}</button></li>
        ))}
      </ul>
      <form onSubmit={submit} className="sv-ask__form">
        <label htmlFor={id} className="sv-visually-hidden">{label}</label>
        <input id={id} className="sv-ask__input" value={input} placeholder={placeholder} disabled={!hasChatModel || chat.loading}
          onChange={event => setInput(event.target.value)} />
      </form>
    </div>
  )
}

/** Chat bubbles: your question right (primary tint), the answer left (§15). */
export function ChatThread({ assistant, empty }) {
  const { messages, chat, chatSource } = assistant
  return (
    <div className="sv-thread" aria-live="polite">
      {messages.length === 0 && !chat.loading && <p className="sv-helper">{empty}</p>}
      {chatSource === 'none' && <p className="sv-helper">No document text is available for this check, so there is nothing to answer from.</p>}
      {messages.map((message, i) => (
        <div key={i} className={'sv-bubble sv-bubble--' + (message.role === 'user' ? 'user' : 'answer')}>
          <span className="sv-visually-hidden">{message.role === 'user' ? 'You: ' : 'Answer: '}</span>
          {message.role === 'user' ? message.content : <Markdown text={message.content} />}
        </div>
      ))}
      {chat.loading && <p className="sv-helper"><span className="sv-dspinner sv-dspinner--11" aria-hidden="true" /> Reading the document…</p>}
      {chat.error && <p role="alert" className="sv-card__error">{chat.error}</p>}
    </div>
  )
}
