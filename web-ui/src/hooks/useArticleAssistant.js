import { useEffect, useState } from 'react'
import { getArticleSummary, postArticleChat, postReferenceFulltext } from '../utils/api'
import { useConfigStore } from '../stores/useConfigStore'

// Build an honest, real-data-only context block for a single reference. Used by
// the per-reference Chat & Summarize mode: since the grounded backend grounds on
// the HOST paper's document (not each reference's full text), we hand the model
// the reference's own metadata + abstract/claim that we DO have, and tell the
// user plainly what it's grounded in. Returns null when nothing real is known.
export function buildReferenceContext(reference) {
  if (!reference) return null
  const e = reference.enrichment || {}
  const title = (reference.title || '').trim()
  const abstract = (e.abstract || '').trim()
  const claim = (e.tldr || '').trim()
  const doi = reference.doi || reference.verified_doi || null
  const ids = []
  if (doi) ids.push(`DOI: ${String(doi).replace(/^https?:\/\/(dx\.)?doi\.org\//i, '')}`)
  if (reference.arxiv_id) ids.push(`arXiv: ${reference.arxiv_id}`)
  const authors = (typeof reference.authors === 'string'
    ? reference.authors
    : Array.isArray(reference.authors)
      ? reference.authors.map(a => (typeof a === 'string' ? a : (a?.name || ''))).filter(Boolean).join(', ')
      : '').trim()
  const year = reference.year ? String(reference.year) : ''
  const venue = (reference.venue || e.venue || '').trim()

  // The strongest real grounding we have for the reference, in priority order.
  const grounding = abstract ? 'abstract' : claim ? 'claim' : title ? 'title' : 'none'
  if (grounding === 'none') return null

  const lines = []
  if (title) lines.push(`Title: ${title}`)
  if (authors) lines.push(`Authors: ${authors}`)
  if (year || venue) lines.push(`Published: ${[venue, year].filter(Boolean).join(', ')}`)
  if (ids.length) lines.push(ids.join('  '))
  if (abstract) lines.push(`Abstract: ${abstract}`)
  else if (claim) lines.push(`Claim (TL;DR): ${claim}`)
  return { text: lines.join('\n'), grounding, title }
}

/**
 * State and requests behind Chat & Summarize (EPIC-D): a grounded one-shot
 * summary and a grounded chat, for the article or (with `reference`) for one
 * reference. `active` starts the per-reference full-text fetch (R43).
 */
export default function useArticleAssistant({ checkId, reference = null, active = false }) {
  // R34 — Chat-with-PDF and Summarize route to independently-selectable models.
  // sendChat uses the chat config; runSummary uses the summary config (which
  // falls back to the chat → extraction/default chain when unset).
  const getSelectedChatConfig = useConfigStore(s => s.getSelectedChatConfig)
  const getSelectedSummaryConfig = useConfigStore(s => s.getSelectedSummaryConfig)
  // Reactively track whether any chat/summarize-capable LLM is configured. The
  // resolved configs fall back to the extraction/default config, so this is null
  // only when no LLM is configured at all (subscribe to configs so the
  // empty-state clears the moment a model is added in Settings).
  const hasChatModel = useConfigStore(s => (s.configs?.length || 0) > 0)

  // Per-reference mode: real, no-fabrication context block built from the
  // reference's own metadata + abstract/claim (whatever we honestly have).
  const refContext = reference ? buildReferenceContext(reference) : null
  const isRefMode = !!reference

  // R43 — per-reference full-text retrieval. When chat opens for a reference,
  // we try to fetch its OWN open-access PDF and ground on the real document.
  // States: { fetching, fullText|null }. fullText is REAL fetched text only;
  // on a miss it stays null and the existing TL;DR disclaimer is kept verbatim.
  const [refFullText, setRefFullText] = useState({ fetching: false, fullText: null, done: false })

  // Summarize state
  const [sum, setSum] = useState({ loading: false, data: null, error: null })
  // Chat state
  const [messages, setMessages] = useState([]) // [{role, content}]
  const [input, setInput] = useState('')
  const [chatSource, setChatSource] = useState(null)
  const [chat, setChat] = useState({ loading: false, error: null })

  // R43 — trigger the reference full-text fetch the first time the panel opens
  // in reference mode. Soft-fails to the TL;DR fallback on any error; runs once
  // per opened reference. Declared before the early returns to honor the Rules
  // of Hooks (the effect body no-ops in non-ref / closed states).
  const refIdentityKey = isRefMode
    ? (reference?.arxiv_id || reference?.doi || reference?.verified_doi || reference?.title || '')
    : ''
  useEffect(() => {
    if (!active || !isRefMode || !checkId || checkId <= 0) return
    if (refFullText.done || refFullText.fetching) return
    let cancelled = false
    setRefFullText({ fetching: true, fullText: null, done: false })
    postReferenceFulltext(checkId, reference)
      .then((res) => {
        if (cancelled) return
        const d = res?.data || {}
        const ft = d.source === 'pdf' && typeof d.grounding === 'string' && d.grounding.trim()
          ? d.grounding
          : null
        setRefFullText({ fetching: false, fullText: ft, done: true })
      })
      .catch(() => {
        // Honest fallback: keep the TL;DR disclaimer verbatim, never fabricate.
        if (!cancelled) setRefFullText({ fetching: false, fullText: null, done: true })
      })
    return () => { cancelled = true }
    // refIdentityKey changes only when the reference itself changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active, isRefMode, checkId, refIdentityKey])


  // Per-feature model routing (R34): Chat-with-PDF and Summarize each resolve
  // their own selected config. The backend accepts a per-call llm_config_id, so
  // each feature can run on a different model.
  const chatConfigPayload = () => {
    const c = getSelectedChatConfig?.()
    return c ? { llm_config_id: c.id } : {}
  }
  const summaryConfigPayload = () => {
    const c = getSelectedSummaryConfig?.()
    return c ? { llm_config_id: c.id } : {}
  }

  // Whether we have the reference's REAL fetched full text to ground on (R43).
  const hasRefFullText = isRefMode && !!refFullText.fullText
  // The effective per-reference grounding source for the badge/summary:
  // 'pdf' when full text was fetched, else the metadata grounding we hold.
  const refGroundingSource = hasRefFullText
    ? 'pdf'
    : (refContext?.grounding === 'abstract' ? 'abstract' : 'pdf')

  // In reference mode, lead the conversation with the reference's own real
  // context as a user turn so the grounded assistant has the reference text to
  // work from (the grounded backend otherwise grounds on the host paper). When
  // we fetched the reference's real full text (R43), use THAT as the grounding;
  // otherwise fall back to the reference's real metadata. No fabrication: only
  // text we actually hold/fetched is included.
  const groundingPreamble = () => {
    if (!isRefMode || !refContext) return []
    if (hasRefFullText) {
      return [{
        role: 'user',
        content:
          'Here is the full text of the reference I want to ask about. Use ONLY ' +
          'this text; if a detail is not present here, say it is not stated ' +
          'rather than guessing.\n\n' + refFullText.fullText,
      }]
    }
    return [{
      role: 'user',
      content:
        'Here is the reference I want to ask about. Use ONLY this text; if a ' +
        'detail is not present here, say it is not stated rather than guessing.\n\n' +
        refContext.text,
    }]
  }

  const runSummary = async () => {
    setSum({ loading: true, data: null, error: null })
    try {
      if (isRefMode) {
        // Summarize via chat in reference mode: the /summarize endpoint grounds
        // on the host paper, so for a single reference we ask the grounded chat
        // to summarize the reference text we supplied — keeping it honest.
        const msgs = [...groundingPreamble(), {
          role: 'user',
          content:
            'Summarize this reference in 3-5 sentences for a researcher: what it ' +
            'addresses, its approach, and its key findings. Use ONLY the text above; ' +
            'omit anything not stated rather than guessing.',
        }]
        const res = await postArticleChat(checkId, msgs, summaryConfigPayload())
        const d = res.data || {}
        setSum({ loading: false, data: { summary: d.answer || '', source: refGroundingSource }, error: null })
        return
      }
      const res = await getArticleSummary(checkId, summaryConfigPayload())
      setSum({ loading: false, data: res.data, error: null })
    } catch (e) {
      setSum({ loading: false, data: null, error: e?.response?.data?.detail || e?.message || 'Summarize failed' })
    }
  }

  // `question` sends a suggested question instead of the typed text.
  const sendChat = async (question) => {
    const q = (typeof question === 'string' ? question : input).trim()
    if (!q || chat.loading) return
    const nextMessages = [...messages, { role: 'user', content: q }]
    setMessages(nextMessages)
    if (typeof question !== 'string') setInput('')
    setChat({ loading: true, error: null })
    try {
      // Reference mode prepends the reference's own real context as a leading
      // turn (not shown in the visible thread) so the grounded assistant has
      // the reference text to answer from.
      const wireMessages = isRefMode ? [...groundingPreamble(), ...nextMessages] : nextMessages
      const res = await postArticleChat(checkId, wireMessages, chatConfigPayload())
      const d = res.data || {}
      setChatSource(d.source || null)
      if (d.source === 'none') {
        // Not an error — an honest limitation. The SourceBanner explains it
        // clearly above the thread instead of a red failure message.
        setChat({ loading: false, error: null })
        return
      }
      setMessages([...nextMessages, { role: 'assistant', content: d.answer || '' }])
      setChat({ loading: false, error: null })
    } catch (e) {
      setChat({ loading: false, error: e?.response?.data?.detail || e?.message || 'Chat failed' })
    }
  }

  return {
    hasChatModel, isRefMode, refContext, refFullText, hasRefFullText,
    sum, runSummary, messages, input, setInput, chat, chatSource, sendChat,
    available: !!checkId && checkId > 0 && (!isRefMode || !!refContext),
  }
}
