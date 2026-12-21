import { useState } from 'react'
import { useAuthStore } from '../../stores/useAuthStore'
import { openExternal, isTauri } from '../../utils/tauriBridge'
import { removeSeenReference } from '../../utils/api'
import { canDeleteLibraryReferences } from '../Library/libraryModel'
import ArticleAssistant from '../MainPanel/ArticleAssistant'
import CitationChoice from './CitationChoice'

/**
 * Shows available enrichment, citation comparisons, and reference actions.
 * ReferenceEnrichmentStrip displays citation and reference counts.
 */
function Pill({ onClick, href, title, color, children, ...buttonProps }) {
  // 8px radius (BUTTON_DESIGN §1.0 / §4.7) — the ONE radius decision; the
  // most-seen pill in the app must read as part of the same family as the
  // re-check/action pills. Dense geometry: --control-pad-x-sm (9px), 11px font.
  const style = {
    display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 9px',
    borderRadius: 'var(--control-radius)', fontSize: 11, fontWeight: 600, lineHeight: 1.6,
    border: '1px solid var(--color-border)',
    cursor: (onClick || href) ? 'pointer' : 'default',
    color: color || 'var(--color-text-secondary)',
    background: 'var(--color-bg-primary)', textDecoration: 'none',
  }
  if (href) {
    return (
      <a href={href} target="_blank" rel="noopener noreferrer" title={title} style={style}
        onClick={(e) => { if (isTauri()) { e.preventDefault(); openExternal(href) } }}>{children}</a>
    )
  }
  // Info-only pills (Topics, Preprint, Funding, status) have no action — render
  // them as a plain span so they don't look/behave like a clickable button.
  if (!onClick) {
    return <span title={title} style={style}>{children}</span>
  }
  return <button type="button" onClick={onClick} title={title} style={style} {...buttonProps}>{children}</button>
}

export default function AdditionalInfoBar({ reference, checkId, chatCheckId, index }) {
  const e = (reference && reference.enrichment) || {}
  const canDelete = useAuthStore(canDeleteLibraryReferences)
  const showChat = chatCheckId > 0
  const [panel, setPanel] = useState(null)  // 'abstract' | 'tldr' | null
  const [rem, setRem] = useState(null)      // null | 'removing' | 'removed' | 'error'
  const [chatPanelHost, setChatPanelHost] = useState(null)
  const toggle = (p) => setPanel((cur) => (cur === p ? null : p))
  const citationWarnings = (reference?.warnings || []).filter(w =>
    (w.warning_type || w.error_type) === 'cache_inconsistency')
  const comparisonAction = citationWarnings.length > 0 ? (
    <Pill key="citations" color="var(--sv-tag-yellow)" onClick={() => toggle('citations')}
      title="Compare citation versions and choose which to accept" aria-expanded={panel === 'citations'}>
      <svg aria-hidden="true" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M10.3 3.9 2.1 18.1A2 2 0 0 0 3.8 21h16.4a2 2 0 0 0 1.7-2.9L13.7 3.9a2 2 0 0 0-3.4 0Z" />
        <path d="M12 9v4m0 4h.01" />
      </svg>
      Compare citations
    </Pill>
  ) : null

  const oaUrl = e.oa_pdf_url || (e.links && e.links.oa_pdf) || null

  // Real OpenAlex signals for the new badges. fields_of_study is an array of real
  // OpenAlex concept names; funders is an array of real funder names. Both omit
  // entirely when absent — no placeholders, no fabricated "description".
  const topics = Array.isArray(e.fields_of_study)
    ? e.fields_of_study.filter(t => typeof t === 'string' && t.trim())
    : []
  const funders = Array.isArray(e.funders)
    ? e.funders.filter(f => typeof f === 'string' && f.trim())
    : []

  // Real verification state (not enrichment): show a live status pill only
  // while this reference is actually queued or being checked.
  const refStatus = reference && reference.status
  const statusPill = refStatus === 'checking'
    ? { label: 'Checking…', title: 'This reference is being verified', color: 'var(--sv-primary)' }
    : refStatus === 'pending'
      ? { label: 'Pending', title: 'Waiting in the verification queue', color: 'var(--color-text-muted)' }
      : null

  const canRemoveFromLibrary = canDelete && !!(reference?.doi || reference?.verified_doi || reference?.arxiv_id || reference?.title)
  const removeFromLibrary = async () => {
    if (rem === 'removing') return
    setRem('removing')
    try {
      await removeSeenReference(reference)
      setRem('removed')
    } catch {
      setRem('error')
    }
  }

  const badges = []
  if (statusPill) badges.push(<Pill key="st" title={statusPill.title} color={statusPill.color}>{statusPill.label}</Pill>)
  if (e.abstract) badges.push(<Pill key="ab" onClick={() => toggle('abstract')} title="Show the abstract">Abstract</Pill>)
  if (e.tldr) badges.push(<Pill key="cl" onClick={() => toggle('tldr')} title="One-line claim (Semantic Scholar TL;DR)" color="var(--sv-tag-yellow)">Claim</Pill>)
  const chatPosition = badges.length
  if (e.is_preprint) badges.push(<Pill key="pp" title="Preprint / posted content (not yet a journal article)" color="var(--sv-tag-yellow)">Preprint</Pill>)
  if (topics.length > 0) badges.push(<Pill key="fos" title={`Fields of study (OpenAlex concepts): ${topics.join(', ')}`}>Topics: {topics.slice(0, 3).join(', ')}{topics.length > 3 ? ` +${topics.length - 3}` : ''}</Pill>)
  // Funding is an ACTIONABLE button (like Abstract / Claim): click to open a
  // panel listing the real funder/grant data. Real-data-gated — only shown when
  // OpenAlex actually returned funders; never fabricated.
  if (funders.length > 0) badges.push(<Pill key="fund" onClick={() => toggle('funding')} title="Show the funding / grant data for this reference" color="var(--sv-primary)">Funding</Pill>)

  const actions = []
  if (oaUrl) actions.push(<Pill key="vp" href={oaUrl} title="Open the open-access full text / PDF" color="var(--sv-primary)">View full text ↗</Pill>)
  if (comparisonAction) actions.push(comparisonAction)
  if (canRemoveFromLibrary) {
    if (rem === 'removed') {
      actions.push(
        <Pill key="rem" title="Removed from the reference library." color="var(--color-text-muted)">
          Removed
        </Pill>
      )
    } else {
      const remLabel = rem === 'removing'
        ? 'Removing…'
        : rem === 'error'
          ? 'Remove failed'
          : 'Remove from library'
      const remTitle = rem === 'error'
        ? 'Could not remove this reference from the library — it may already be gone, or the request failed. Try again.'
        : 'Remove this reference from the reference library.'
      actions.push(
        <Pill key="rem"
          onClick={rem === 'removing' ? undefined : removeFromLibrary}
          title={remTitle}
          color={rem === 'error' ? 'var(--sv-tag-red)' : 'var(--color-text-muted)'}>
          {remLabel}
        </Pill>
      )
    }
  }

  if (!showChat && badges.length === 0 && actions.length === 0) return null

  return (
    <div className="mt-2">
      <div className="flex flex-wrap items-center gap-1.5">
        {badges.length > 0 && (
          <span className="text-xs font-medium mr-0.5" style={{ color: 'var(--color-text-muted)' }}>Additional Info:</span>
        )}
        {badges.slice(0, chatPosition)}
        {showChat && (
          <ArticleAssistant checkId={chatCheckId} reference={reference} referencePanelHost={chatPanelHost} />
        )}
        {badges.slice(chatPosition)}
        {actions}
      </div>
      {showChat && <div ref={setChatPanelHost} className="mt-1.5 empty:hidden" />}
      {panel === 'citations' && citationWarnings.map(warning => (
        <CitationChoice key={warning.cached_identity} reference={reference} warning={warning} checkId={checkId} index={index} />
      ))}
      {panel === 'abstract' && e.abstract && (
        <div className="mt-1.5 text-xs rounded-md p-2.5" style={{ background: 'var(--color-bg-primary)', border: '1px solid var(--color-border)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>
          {e.abstract}
        </div>
      )}
      {panel === 'tldr' && e.tldr && (
        <div className="mt-1.5 text-xs rounded-md p-2.5" style={{ background: 'var(--color-bg-primary)', border: '1px solid var(--color-border)', color: 'var(--color-text-primary)', lineHeight: 1.55 }}>
          <span style={{ fontWeight: 700 }}>Claim (TL;DR): </span>{e.tldr}
          <div className="mt-1" style={{ color: 'var(--color-text-muted)' }}>Machine-generated summary (Semantic Scholar) — verify against the article.</div>
        </div>
      )}
      {panel === 'funding' && funders.length > 0 && (
        <div className="mt-1.5 text-xs rounded-md p-2.5" style={{ background: 'var(--color-bg-primary)', border: '1px solid var(--color-border)', color: 'var(--color-text-secondary)', lineHeight: 1.55 }}>
          <span style={{ fontWeight: 700, color: 'var(--color-text-primary)' }}>Funding</span>
          <ul className="mt-1 pl-4" style={{ listStyleType: 'disc' }}>
            {funders.map((f, i) => <li key={i}>{f}</li>)}
          </ul>
          <div className="mt-1" style={{ color: 'var(--color-text-muted)' }}>Funders / grants (OpenAlex) — verify against the article.</div>
        </div>
      )}
    </div>
  )
}
