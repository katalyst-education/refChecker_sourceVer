import { useState } from 'react'
import { createPortal } from 'react-dom'
import { useActionGrid } from './ActionPanelGrid'

const GRID_ID = 'assistant'
import useArticleAssistant from '../../hooks/useArticleAssistant'
import { useSettingsStore } from '../../stores/useSettingsStore'
import Button from '../common/Button'
import IconButton from '../common/IconButton'
import LabelSizer from '../common/LabelSizer'
import Markdown from '../common/Markdown'

const CHAT_ICON = (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>
)
const CLOSE_ICON = (
  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
)

// macOS-native segmented tab with the MANDATED hidden-bold sizer
// (BUTTON_DESIGN §3.4b): a hidden 600-weight copy reserves the active width so
// switching Summarize↔Chat (which changes the weight) can never reflow a tab.
function SegmentedTab({ label, active, onClick }) {
  return (
    <button type="button" role="tab" aria-selected={active} onClick={onClick}
      className="rc-segment rc-control">
      <span aria-hidden="true"
        style={{ fontWeight: 600, visibility: 'hidden', display: 'block', height: 0, overflow: 'hidden', padding: '0 10px' }}>
        {label}
      </span>
      <span style={{
        fontWeight: active ? 600 : 500, position: 'absolute', inset: 0,
        display: 'flex', alignItems: 'center', justifyContent: 'center',
      }}>
        {label}
      </span>
    </button>
  )
}

/**
 * Grounded Chat-with-PDF + Summarize (EPIC-D). Two tabs:
 *   • Summarize — a one-shot grounded summary of the article.
 *   • Chat — ask questions answered ONLY from the article's own text.
 *
 * Honest by construction:
 *   • The backend answers strictly from the delimited document block and
 *     abstains ("the article does not state this") rather than guessing.
 *   • A source badge shows whether the answer is grounded in the full PDF
 *     body or only the abstract. When source==='abstract' an explicit
 *     "answering from abstract only" banner is shown.
 *   • When no article text is available (source==='none') the feature is
 *     disabled honestly — no LLM call is made.
 *   • When no Chat & Summarize LLM is configured, a clear, non-blocking
 *     empty-state links straight to Settings → LLM rather than failing on
 *     the first request.
 */

const SOURCE_LABEL = { pdf: 'full text', abstract: 'abstract only', none: 'no text' }


/**
 * Non-blocking empty-state shown when no Chat & Summarize LLM is configured.
 * Honest: explains why nothing can run yet and links to the exact Settings
 * pane where the model is selected, instead of a silent disable or a
 * confusing backend error on the first request.
 */
function NoModelEmptyState({ verb }) {
  const openSettings = useSettingsStore(s => s.openSettings)
  return (
    <div className="text-sm rounded-md px-3 py-2.5"
      style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)' }}>
      No Chat &amp; Summarize model is configured yet, so there’s nothing to {verb} with.
      {' '}
      <button type="button" onClick={() => openSettings('LLM')}
        className="underline font-medium"
        style={{ color: 'var(--color-accent)' }}>
        Configure a Chat &amp; Summarize model in Settings →
      </button>
    </div>
  )
}

function SourceBadge({ source }) {
  if (!source) return null
  const isAbstract = source === 'abstract'
  const color = source === 'pdf' ? 'var(--color-success)'
    : isAbstract ? 'var(--color-warning)' : 'var(--color-text-muted)'
  return (
    <span className="inline-flex items-center text-xs font-semibold"
      style={{
        color, background: 'var(--color-bg-tertiary)', border: `1px solid ${color}`,
        borderRadius: 'var(--control-radius)', padding: '0 var(--control-pad-x-sm)',
        height: 'var(--control-h-sm)', boxSizing: 'border-box',
      }}
      title="Where the answer is grounded">
      grounded: {SOURCE_LABEL[source] || source}
    </span>
  )
}

// Honest grounding banner. Shown when answers are limited by the available
// source text: 'abstract' (abstract only) or 'none' (no document text at all).
function SourceBanner({ source }) {
  if (source !== 'abstract' && source !== 'none') return null
  const text = source === 'abstract'
    ? 'Answering from the abstract only — the full text wasn’t available for this article, so answers are limited to what the abstract states.'
    : 'No document text is available for this article, so there’s nothing to ground answers in. This can happen when the PDF couldn’t be read or hasn’t been processed yet.'
  return (
    <div className="text-xs mt-2 rounded-md px-2.5 py-1.5"
      style={{ color: 'var(--color-warning)', background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-warning)' }}>
      {text}
    </div>
  )
}

// Honest banner for per-reference mode (R43).
//
// We first try to fetch the reference's OWN open-access full text (arXiv →
// OpenAlex best_oa_location / Unpaywall). Three honest states:
//   • fetching  — retrieval is in flight ("Fetching full text…").
//   • 'pdf'     — real full text was fetched → "grounded in the full text".
//   • else      — no OA PDF resolved → fall back to the reference's real
//                 metadata (abstract → TL;DR claim → title) and keep the
//                 existing TL;DR-only disclaimer VERBATIM (no fabrication).
function ReferenceGroundingBanner({ grounding, fetching, hasFullText }) {
  if (fetching) {
    return (
      <div className="text-xs mt-2 mb-2 rounded-md px-2.5 py-1.5"
        style={{ color: 'var(--color-text-secondary)', background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)' }}>
        Fetching full text…
      </div>
    )
  }
  if (hasFullText) {
    return (
      <div className="text-xs mt-2 mb-2 rounded-md px-2.5 py-1.5"
        style={{ color: 'var(--color-success)', background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-success)' }}>
        Text was extracted from an open-access PDF of this reference. The assistant is instructed
        to use the available extracted text, but responses may be incomplete or inaccurate.
      </div>
    )
  }
  const what = grounding === 'abstract'
    ? 'this reference’s abstract'
    : grounding === 'claim'
      ? 'this reference’s one-line claim (TL;DR)'
      : 'this reference’s title and metadata only'
  return (
    <div className="text-xs mt-2 mb-2 rounded-md px-2.5 py-1.5"
      style={{ color: 'var(--color-warning)', background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-warning)' }}>
      Text from an open-access PDF of this reference isn’t available, so the reference context is
      limited to {what}. The assistant is instructed to use the available text, but responses may
      be incomplete or inaccurate.
    </div>
  )
}

/**
 * @param {object} props
 * @param {number} props.checkId  The host check to ground the grounded backend on.
 * @param {object} [props.reference]  When provided, the assistant chats/summarizes
 *   about THIS reference instead of the host paper. Since the grounded backend
 *   grounds on the host paper's document (not the reference's own full text,
 *   which we don't have), reference-mode hands the model the reference's real
 *   metadata + abstract/claim and labels itself honestly.
 * @param {string} [props.label]  Optional custom trigger-button label.
 * @param {HTMLElement} [props.referencePanelHost]  Container below the reference controls.
 */
export default function ArticleAssistant({ checkId, reference = null, label = null, referencePanelHost = null }) {
  const [open, setOpen] = useState(false)
  const [tab, setTab] = useState('summarize')
  // In the 2×2 action grid the open/close state is owned by the grid
  // coordinator (accordion); standalone (reference-card mode) it uses local
  // `open`. The reference-grounding effect is reference-mode-only, so it
  // never fires in grid (article) mode — driving open via the grid is safe.
  const grid = useActionGrid()
  const isOpen = grid ? grid.isOpen(GRID_ID) : open
  const openPanel = () => { if (grid) grid.open(GRID_ID); else setOpen(true) }
  const closePanel = () => { if (grid) grid.close(); else setOpen(false) }
  const {
    hasChatModel, isRefMode, refContext, refFullText, hasRefFullText,
    sum, runSummary, messages, input, setInput, chat, chatSource, sendChat,
  } = useArticleAssistant({ checkId, reference, active: open })

  if (!checkId || checkId <= 0) return null
  // Per-reference mode needs at least one real, citable scrap of the reference's
  // own text (abstract → claim → title). With nothing real to ground on, omit
  // the button entirely rather than offer a chat that would have to fabricate.
  if (isRefMode && !refContext) return null

  const summary = sum.data
  const summaryNone = summary && summary.source === 'none'

  const triggerPill = (
    <Button size="pill" variant="outline" onClick={openPanel} icon={CHAT_ICON}
      className={grid ? 'rc-grid-trigger' : ''}
      style={isRefMode ? {
        height: 'var(--control-h-sm)',
        minHeight: 'var(--control-h-sm)',
        padding: '0 var(--control-pad-x-sm)',
        fontSize: 11,
        gap: 4,
        color: 'var(--color-text-secondary)',
        backgroundColor: 'var(--color-bg-primary)',
        border: '1px solid var(--color-border)',
      } : undefined}
      title={isRefMode
        ? 'Chat about this reference or summarize it with the reference’s available text supplied as context'
        : 'Summarize this article or ask questions with the article’s own text supplied as context'}>
      {label || (isRefMode ? 'Chat about this reference' : 'Chat & Summarize')}
    </Button>
  )

  const panel = (
    <div className={`rounded-lg p-3 text-sm${grid ? ' rc-action-details' : ''}`}
      style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
          {/* macOS-native segmented control — active state is a filled segment
              (a moving background), never an added border, so Summarize↔Chat
              never reflows (BUTTON_DESIGN §3.4b). */}
          <div className="flex items-center gap-2 mb-3" role="tablist">
            <div className="rc-segmented">
              <SegmentedTab label="Summarize" active={tab === 'summarize'} onClick={() => setTab('summarize')} />
              <SegmentedTab label="Chat" active={tab === 'chat'} onClick={() => setTab('chat')} />
            </div>
            <IconButton onClick={closePanel} title="Close" aria-label="Close assistant" className="ml-auto"
              style={{ color: 'var(--color-text-muted)' }}>
              {CLOSE_ICON}
            </IconButton>
          </div>

          {tab === 'summarize' ? (
            <div>
              {isRefMode && hasChatModel && <ReferenceGroundingBanner grounding={refContext.grounding} fetching={refFullText.fetching} hasFullText={hasRefFullText} />}
              {!hasChatModel && <NoModelEmptyState verb="summarize" />}
              {hasChatModel && !summary && (
                <Button size="pill" variant="outline" onClick={runSummary} loading={sum.loading}>
                  <LabelSizer candidates={[
                    'Summarizing…',
                    isRefMode ? 'Summarize this reference' : 'Summarize this article',
                  ]}>
                    {sum.loading ? 'Summarizing…' : (isRefMode ? 'Summarize this reference' : 'Summarize this article')}
                  </LabelSizer>
                </Button>
              )}
              {sum.error && <div className="text-xs mt-1" style={{ color: 'var(--color-error)' }}>{sum.error}</div>}
              {summaryNone && (
                <div className="mt-1">
                  <SourceBadge source="none" />
                  <SourceBanner source="none" />
                </div>
              )}
              {summary && !summaryNone && (
                <div>
                  <div className="flex items-center gap-2 mb-1.5">
                    <span style={{ fontWeight: 700, color: 'var(--color-text-primary)' }}>Summary</span>
                    {!isRefMode && <SourceBadge source={summary.source} />}
                  </div>
                  {!isRefMode && <SourceBanner source={summary.source} />}
                  <Markdown className="text-sm mt-2" style={{ color: 'var(--color-text-primary)' }} text={summary.summary} />
                </div>
              )}
            </div>
          ) : (
            <div>
              {isRefMode && hasChatModel && <ReferenceGroundingBanner grounding={refContext.grounding} fetching={refFullText.fetching} hasFullText={hasRefFullText} />}
              {!isRefMode && chatSource && (
                <div className="flex items-center gap-2 mb-1.5">
                  <SourceBadge source={chatSource} />
                </div>
              )}
              {!isRefMode && <SourceBanner source={chatSource} />}
              {!hasChatModel && <div className="mb-2"><NoModelEmptyState verb="chat" /></div>}
              <div className="space-y-2 mb-2 max-h-72 overflow-y-auto">
                {hasChatModel && messages.length === 0 && (
                  <div className="text-xs" style={{ color: 'var(--color-text-muted)' }}>
                    {isRefMode
                      ? 'Ask a question about this reference. The assistant is instructed to use the available reference text, but responses may be incomplete or inaccurate.'
                      : 'Ask a question about this article. The assistant is instructed to use the available article text, but responses may be incomplete or inaccurate.'}
                  </div>
                )}
                {messages.map((m, i) => (
                  <div key={i} className="text-sm rounded-md px-2.5 py-1.5"
                    style={{
                      background: m.role === 'user' ? 'var(--color-bg-tertiary)' : 'var(--color-bg-primary)',
                      color: 'var(--color-text-primary)',
                      border: '1px solid var(--color-border)',
                    }}>
                    <span style={{ fontWeight: 700, color: 'var(--color-text-secondary)' }}>
                      {m.role === 'user' ? 'You' : (isRefMode ? 'Reference' : 'Article')}:
                    </span>{' '}
                    {m.role === 'user'
                      ? <span className="whitespace-pre-wrap">{m.content}</span>
                      : <Markdown text={m.content} style={{ display: 'inline' }} />}
                  </div>
                ))}
                {chat.loading && (
                  <div className="text-xs" style={{ color: 'var(--color-text-muted)' }}>
                    {isRefMode ? 'Reading the reference…' : 'Reading the article…'}
                  </div>
                )}
              </div>
              {chat.error && <div className="text-xs mb-1" style={{ color: 'var(--color-error)' }}>{chat.error}</div>}
              <div className="flex items-center" style={{ gap: 8 }}>
                <input
                  value={input}
                  onChange={e => setInput(e.target.value)}
                  onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendChat() } }}
                  placeholder={hasChatModel ? (isRefMode ? 'Ask about this reference…' : 'Ask about the article…') : 'Configure a model in Settings to chat'}
                  className="flex-1 text-sm"
                  style={{
                    // box-sizing:border-box is REQUIRED (BUTTON_DESIGN §3.4d): without
                    // it the bordered input renders 30px and is 2px taller than the
                    // 28px Send button on a row whose whole goal is alignment.
                    height: 'var(--control-h)', padding: '0 10px',
                    borderRadius: 'var(--control-radius)', border: 'var(--control-border)',
                    background: 'var(--color-bg-primary)', color: 'var(--color-text-primary)',
                    boxSizing: 'border-box',
                  }}
                  disabled={chat.loading || !hasChatModel}
                />
                {/* Fixed minWidth so the disabled↔enabled↔sending states never
                    resize Send; the spinner shows in its icon slot while sending,
                    and the label width is reserved (BUTTON_DESIGN §3.4d). */}
                <Button size="pill" variant="primary" onClick={sendChat} loading={chat.loading}
                  disabled={!input.trim() || !hasChatModel}
                  style={{ minWidth: 64 }}>
                  <LabelSizer candidates={['Send', 'Sending…']}>{chat.loading ? 'Sending…' : 'Send'}</LabelSizer>
                </Button>
              </div>
            </div>
          )}
        </div>
  )

  // Keep the trigger in the toolbar and open the assistant in the full-width host.
  if (grid) {
    return (
      <div className="rc-grid-cell">
        {triggerPill}
        {isOpen && grid.host ? createPortal(panel, grid.host) : null}
      </div>
    )
  }

  if (isOpen && referencePanelHost) return createPortal(panel, referencePanelHost)
  return <div>{isOpen ? panel : triggerPill}</div>
}
