import { useState, useEffect, useRef } from 'react'
import { useStyleStore } from '../../stores/useStyleStore'
import { patchCompletedReference } from '../../stores/useReferenceSearchStore'
import {
  citedSnapshot,
  CITATION_STYLE_DEFAULTS,
  CITATION_STYLES,
  exportReferenceAsStyle,
} from '../../utils/formatters'
import {
  beginAuthenticatedSourceSession,
  completeAuthenticatedSourceSession,
  resolveDoi,
  getReferenceInvestigations,
  investigateReferenceSuggestion,
} from '../../utils/api'
import ReferenceLinksList from '../ReferenceCard/ReferenceLinksList'
import { collectCandidateLinks, collectReferenceLinks } from '../../utils/referenceLinks'
import { getReviewList } from '../../utils/referenceStatus'

const databaseStatusLabel = (status) => ({
  matched: 'Match',
  confirmed_same_work: 'Confirmed',
  verified_fulltext_evidence: 'Full-text match',
  no_match: 'No match',
  rejected_wrong_paper: 'Rejected wrong paper',
  excluded_wrong_match: 'Excluded: likely wrong match',
  metadata_conflict: 'Metadata conflict',
  rate_limited: 'Rate limited',
  timed_out: 'Timed out',
  failed: 'Failed',
  cancelled: 'Cancelled',
  searching: 'Searching',
  waiting: 'Waiting',
  not_searched: 'Not searched',
}[status] || String(status || 'Waiting').replaceAll('_', ' '))

const databaseStatusColor = (status) => {
  if (['matched', 'confirmed_same_work', 'verified_fulltext_evidence'].includes(status)) return 'var(--color-success, #16a34a)'
  if (status === 'searching') return 'var(--color-accent)'
  if (status === 'metadata_conflict') return 'var(--color-warning, #d97706)'
  if (['failed', 'timed_out', 'rate_limited', 'excluded_wrong_match'].includes(status)) return 'var(--color-error, #ef4444)'
  return 'var(--color-text-muted)'
}

const candidateAuthorText = (candidate) => {
  const values = Array.isArray(candidate?.authors)
    ? candidate.authors
    : candidate?.authors ? [candidate.authors] : []
  return values.map(author => {
    if (typeof author === 'string') return author
    return author?.name || author?.display_name || ''
  }).filter(Boolean).join(', ')
}

const LoadingSpinner = ({ className = 'h-3.5 w-3.5' }) => (
  <svg
    aria-hidden="true"
    className={`motion-safe:animate-spin shrink-0 ${className}`}
    fill="none"
    viewBox="0 0 24 24"
  >
    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
  </svg>
)

export function AddReferencePanel({ newRef, setNewRef, busyKey, onSave, onCancel }) {
  const disabled = busyKey === '__add__'
  // Two entry modes:
  //   'doi'    — paste a DOI, click Resolve, all fields auto-fill from CrossRef.
  //   'manual' — fill in title/authors/year/etc. by hand (the original form).
  // We default to 'doi' because that's the path the user explicitly asked
  // for ("Automated reference adding by only doi"); the manual form stays
  // available for cases where CrossRef doesn't have the paper.
  const [mode, setMode] = useState('doi')
  const [doiInput, setDoiInput] = useState(newRef.doi || '')
  const [resolving, setResolving] = useState(false)
  const [resolveError, setResolveError] = useState(null)
  const [resolved, setResolved] = useState(null) // { title, authors, year, venue }

  const handleResolve = async () => {
    const value = (doiInput || '').trim()
    if (!value) { setResolveError('Enter a DOI first'); return }
    setResolving(true); setResolveError(null); setResolved(null)
    try {
      const res = await resolveDoi(value)
      const meta = res?.data || {}
      const authorsText = Array.isArray(meta.authors) ? meta.authors.join(', ') : (meta.authors || '')
      setNewRef({
        ...newRef,
        title: meta.title || '',
        authors: authorsText,
        year: meta.year ? String(meta.year) : '',
        doi: meta.doi || value,
        arxiv_id: newRef.arxiv_id || '',
      })
      setResolved(meta)
    } catch (e) {
      setResolveError(e?.response?.data?.detail || e?.message || 'Resolution failed')
    } finally {
      setResolving(false)
    }
  }

  const handleAddAndResolve = async () => {
    // Convenience: if the user clicks Add reference with only a DOI typed
    // but never clicked Resolve, the backend will still fall back to
    // CrossRef inside the add endpoint — so just forward what we have.
    // setNewRef is async (React state batch), so we can't depend on
    // newRef.doi being updated by the time onSave reads it; pass the
    // typed DOI through onSave's override path instead. The parent's
    // handleAddRef accepts a patch and merges it over its closure of
    // newRef before building the request body.
    if (mode === 'doi' && doiInput && !newRef.doi) {
      const trimmed = doiInput.trim()
      setNewRef({ ...newRef, doi: trimmed })
      onSave({ doi: trimmed })
      return
    }
    onSave()
  }

  const switchMode = (next) => {
    setMode(next)
    setResolveError(null)
  }

  const fieldStyle = { borderColor: 'var(--color-border)', background: 'var(--color-bg-secondary)' }

  return (
      <div
          className="px-4 py-3 border-t text-sm"
          style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-tertiary)' }}
      >
        {/* Mode toggle — tab strip */}
        <div className="flex items-center gap-1 mb-3 text-xs">
          <button
              onClick={() => switchMode('doi')}
              className="px-2 py-1 rounded font-medium"
              style={{
                background: mode === 'doi' ? 'var(--color-accent)' : 'transparent',
                color: mode === 'doi' ? '#fff' : 'var(--color-text-secondary)',
                border: '1px solid var(--color-border)',
              }}
          >
            By DOI (auto-fill)
          </button>
          <button
              onClick={() => switchMode('manual')}
              className="px-2 py-1 rounded font-medium"
              style={{
                background: mode === 'manual' ? 'var(--color-accent)' : 'transparent',
                color: mode === 'manual' ? '#fff' : 'var(--color-text-secondary)',
                border: '1px solid var(--color-border)',
              }}
          >
            Manual entry
          </button>
        </div>

        {mode === 'doi' ? (
            <div>
              <div className="flex gap-2">
                <input
                    className="flex-1 px-2 py-1 rounded border"
                    placeholder="DOI (e.g. 10.1038/s41586-023-06924-6) or https://doi.org/..."
                    value={doiInput}
                    onChange={e => setDoiInput(e.target.value)}
                    onKeyDown={e => { if (e.key === 'Enter' && !resolving) handleResolve() }}
                    style={fieldStyle}
                />
                <button
                    onClick={handleResolve}
                    disabled={resolving || !doiInput.trim()}
                    className="px-3 py-1 rounded text-sm font-medium"
                    style={{
                      background: 'var(--color-accent)',
                      color: '#fff',
                      opacity: (resolving || !doiInput.trim()) ? 0.6 : 1,
                    }}
                >
                  {resolving ? 'Resolving…' : 'Resolve'}
                </button>
              </div>
              {resolveError && (
                  <div className="mt-2 text-xs" style={{ color: 'var(--color-error, #ef4444)' }}>
                    {resolveError}
                  </div>
              )}
              {resolved && (
                  <div
                      className="mt-2 p-2 rounded text-xs"
                      style={{
                        background: 'var(--color-bg-secondary)',
                        border: '1px solid var(--color-border)',
                        color: 'var(--color-text-primary)',
                      }}
                  >
                    <div style={{ fontWeight: 600 }}>{resolved.title || '(no title)'}</div>
                    {(resolved.authors || []).length > 0 && (
                        <div style={{ color: 'var(--color-text-muted)', marginTop: 2 }}>
                          {(resolved.authors || []).slice(0, 6).join(', ')}
                          {(resolved.authors || []).length > 6 ? ', …' : ''}
                        </div>
                    )}
                    <div style={{ color: 'var(--color-text-muted)', marginTop: 2 }}>
                      {resolved.venue || '—'}{resolved.year ? ` · ${resolved.year}` : ''}
                    </div>
                  </div>
              )}
              <div className="mt-1 text-xs" style={{ color: 'var(--color-text-muted)' }}>
                Paste a DOI and we'll fill in title, authors, year, and venue from CrossRef.
                If you skip Resolve, we'll still try when you click Add.
              </div>
            </div>
        ) : (
            <div className="grid grid-cols-2 gap-2">
              <input
                  className="px-2 py-1 rounded border"
                  placeholder="Title"
                  value={newRef.title}
                  onChange={e => setNewRef({ ...newRef, title: e.target.value })}
                  style={fieldStyle}
              />
              <input
                  className="px-2 py-1 rounded border"
                  placeholder="Authors (comma-separated)"
                  value={newRef.authors}
                  onChange={e => setNewRef({ ...newRef, authors: e.target.value })}
                  style={fieldStyle}
              />
              <input
                  className="px-2 py-1 rounded border"
                  placeholder="Year"
                  value={newRef.year}
                  onChange={e => setNewRef({ ...newRef, year: e.target.value })}
                  style={fieldStyle}
              />
              <input
                  className="px-2 py-1 rounded border"
                  placeholder="DOI"
                  value={newRef.doi}
                  onChange={e => setNewRef({ ...newRef, doi: e.target.value })}
                  style={fieldStyle}
              />
              <input
                  className="px-2 py-1 rounded border col-span-2"
                  placeholder="arXiv ID (e.g. 2401.12345)"
                  value={newRef.arxiv_id}
                  onChange={e => setNewRef({ ...newRef, arxiv_id: e.target.value })}
                  style={fieldStyle}
              />
            </div>
        )}
        <div className="mt-2 flex gap-2 justify-end">
          <button
              onClick={onCancel}
              className="px-3 py-1 rounded text-sm"
              style={{ borderColor: 'var(--color-border)', border: '1px solid' }}
          >
            Cancel
          </button>
          <button
              onClick={handleAddAndResolve}
              disabled={disabled}
              className="px-3 py-1 rounded text-sm"
              style={{ background: 'var(--color-accent)', color: '#fff', opacity: disabled ? 0.6 : 1 }}
          >
            {disabled ? 'Adding…' : 'Add reference'}
          </button>
        </div>
      </div>
  )
}


export function SuggestAltPanel({ suggestFor, onClose }) {
  const format = useStyleStore(s => s.format)
  const styleOptions = useStyleStore(s => s.styleOptions)
  const [investigations, setInvestigations] = useState({})
  const [history, setHistory] = useState({ status: 'idle', items: [] })
  const [historyRefresh, setHistoryRefresh] = useState(0)
  const generation = useRef(0)
  const historyGeneration = useRef(0)
  useEffect(() => {
    generation.current += 1
    setInvestigations({})
    return () => { generation.current += 1 }
  }, [suggestFor?.check_id, suggestFor?.api_ref_id])
  useEffect(() => {
    const currentGeneration = ++historyGeneration.current
    if (!suggestFor?.check_id || !suggestFor?.api_ref_id) {
      setHistory({ status: 'ready', items: [] })
      return undefined
    }
    setHistory({ status: 'loading', items: [] })
    getReferenceInvestigations(suggestFor.check_id, suggestFor.api_ref_id)
      .then(response => {
        if (currentGeneration === historyGeneration.current) {
          setHistory({ status: 'ready', items: response.data?.investigations || [] })
        }
      })
      .catch(error => {
        if (currentGeneration === historyGeneration.current) {
          setHistory({
            status: 'failed',
            items: [],
            message: error?.response?.data?.detail || error?.message || 'Investigation history could not be loaded',
          })
        }
      })
    return () => { historyGeneration.current += 1 }
  }, [suggestFor?.check_id, suggestFor?.api_ref_id, historyRefresh])
  const investigate = async (candidate, index) => {
    const currentGeneration = generation.current
    setInvestigations(prev => ({ ...prev, [index]: { status: 'running' } }))
    try {
      const response = await investigateReferenceSuggestion(suggestFor.check_id, suggestFor.api_ref_id, candidate)
      if (response.data?.saved && response.data?.updated_reference) {
        patchCompletedReference({ check_id: suggestFor.check_id, reference_key: suggestFor.ref_id }, response.data.updated_reference)
      }
      if (currentGeneration === generation.current) {
        setInvestigations(prev => ({ ...prev, [index]: { status: 'completed', ...response.data } }))
        setHistoryRefresh(value => value + 1)
      }
    } catch (error) {
      if (currentGeneration === generation.current) {
        setInvestigations(prev => ({ ...prev, [index]: { status: 'failed', message: error?.response?.data?.detail || error?.message || 'Investigation failed' } }))
        // A 409 can still have created an audit record for the concurrent edit.
        // Reloading also keeps the panel authoritative after any server response.
        setHistoryRefresh(value => value + 1)
      }
    }
  }
  if (!suggestFor) return null

  const styleLabel = CITATION_STYLES.find(s => s.id === format)?.label
    || (format.startsWith('custom:') ? 'Custom' : format)
  const effectiveOptions = {
    ...(CITATION_STYLE_DEFAULTS[format] || {}),
    ...(styleOptions || {}),
  }
  const renderInStyle = (candidate, index) => {
    try {
      return exportReferenceAsStyle(candidate, format, index, effectiveOptions)
    } catch {
      return candidate.title || ''
    }
  }
  const copyToClipboard = async (text) => {
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      // Clipboard access may be unavailable outside a secure browser context.
    }
  }

  return (
    <div
      className="px-4 py-3 border-t text-sm"
      style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-tertiary)' }}
    >
      <div className="flex items-center justify-between mb-2">
        <strong>Suggested alternatives for ref {suggestFor.ref_id}</strong>
        <div className="flex items-center gap-2">
          <span className="text-xs" style={{ color: 'var(--color-text-muted)' }}>
            rendered as {styleLabel}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="text-xs px-2 py-0.5 rounded border"
            style={{ borderColor: 'var(--color-border)' }}
          >
            Close
          </button>
        </div>
      </div>
      {(!suggestFor.candidates || suggestFor.candidates.length === 0) ? (
        <div style={{ color: 'var(--color-text-muted)' }}>No alternatives found.</div>
      ) : (
        <ul className="space-y-2">
          {suggestFor.candidates.map((candidate, index) => {
            const styled = renderInStyle(candidate, index)
            const investigation = investigations[index]
            const result = investigation?.reference
            return (
              <li
                key={`${candidate.doi || candidate.arxiv_id || candidate.title || 'candidate'}-${index}`}
                className="flex flex-col gap-1 rounded-md p-2"
                style={{ background: 'var(--color-bg-secondary)', border: candidate.strong_fit ? '2px solid var(--color-accent)' : '1px solid var(--color-border)' }}
              >
                {candidate.strong_fit && (
                  <div style={{ color: 'var(--color-accent)', fontWeight: 600 }}>
                    Strong citation fit · {(candidate.fit_reasons || []).join(' · ')}
                  </div>
                )}
                <div className="flex items-start justify-between gap-2">
                  <div
                    className="flex-1 min-w-0"
                    style={{
                      color: 'var(--color-text-primary)',
                      fontFamily: format === 'bibtex' || format === 'bibitem' ? 'ui-monospace, monospace' : undefined,
                      fontSize: format === 'bibtex' || format === 'bibitem' ? '0.78rem' : undefined,
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                    }}
                  >
                    {styled}
                  </div>
                  <button
                    type="button"
                    onClick={() => copyToClipboard(styled)}
                    className="text-xs px-2 py-0.5 rounded flex-shrink-0"
                    style={{
                      border: '1px solid var(--color-border)',
                      background: 'var(--color-bg-primary)',
                      color: 'var(--color-text-secondary)',
                    }}
                    title="Copy this citation"
                  >
                    Copy
                  </button>
                </div>
                <div className="flex items-center gap-2 flex-wrap text-xs" style={{ color: 'var(--color-text-muted)' }}>
                  {(candidate.sources || (candidate.source ? [candidate.source] : [])).map(source => (
                    <span
                      key={source}
                      className="px-1.5 py-0.5 rounded"
                      style={{ background: 'var(--color-bg-tertiary)', border: '1px solid var(--color-border)' }}
                    >
                      {source === 'semantic_scholar' ? 'S2' : source}
                    </span>
                  ))}
                  {!result && (candidate.discovery_status === 'llm_only' || (!candidate.discovery_status && candidate.source === 'llm')) && (
                    <span>AI suggestion · not independently verified</span>
                  )}
                  {!result && candidate.discovery_status === 'database_candidate' && <span>Found in database search · verification pending</span>}
                  {result && <span>Source check: {result.status || 'unverified'}</span>}
                  {typeof candidate.overlap === 'number' && candidate.overlap > 0 && (
                    <span
                      className="px-1.5 py-0.5 rounded"
                      style={{
                        background: 'rgba(34,197,94,0.12)',
                        color: 'var(--color-success, #16a34a)',
                        border: '1px solid rgba(34,197,94,0.35)',
                      }}
                      title="Shares references with this paper's bibliography"
                    >
                      shares {candidate.overlap} ref{candidate.overlap === 1 ? '' : 's'}
                      {candidate.overlap_winner ? ' · most shared references' : ''}
                    </span>
                  )}
                  <ReferenceLinksList links={collectCandidateLinks(candidate)} summary="Source links" />
                </div>
                {candidate.reason && (
                  <div style={{ color: 'var(--color-text-muted)', fontSize: '0.8em', fontStyle: 'italic' }}>
                    {candidate.reason}
                  </div>
                )}
                {suggestFor.check_id && suggestFor.api_ref_id && (
                  <button
                    type="button"
                    className="text-xs px-2 py-1 rounded border self-start"
                    disabled={Object.values(investigations).some(item => item.status === 'running')}
                    onClick={() => investigate(candidate, index)}
                  >
                    {investigation?.status === 'running' ? 'Investigating…' : 'Investigate this suggestion'}
                  </button>
                )}
                {investigation && (
                  <div role="status" className="text-xs space-y-1">
                    {investigation.status === 'running' && <p>Checking this candidate against the configured sources. A confirmation of the original citation will be saved automatically.</p>}
                    {investigation.status === 'failed' && <p>{investigation.message}</p>}
                    {result && <>
                      <p>Investigation result: {result.status || 'unverified'}. {investigation.saved ? 'Original reference verified and saved.' : 'Original reference unchanged.'}</p>
                      {investigation.saved && <p>{investigation.cache_saved ? 'Saved to the local reference database.' : 'The check was saved, but the local reference database could not be updated.'}</p>}
                      {!investigation.saved && investigation.save_reason === 'retrieved_metadata_differs' && <p>The retrieved source differs from the original citation. Review the field comparison before applying any correction.</p>}
                      {investigation.save_reason === 'insufficient_evidence' && <p>The retrieved source does not confirm every cited field.</p>}
                      {investigation.save_reason === 'source_accessibility_only' && <p>The link's accessibility does not confirm the citation metadata. The original reference was not marked verified.</p>}
                      {result.matched_database && <p>Matched source: {result.matched_database}</p>}
                      {[...(result.errors || []), ...(result.warnings || [])].map((finding, i) => (
                        <p key={i}>{finding.error_details || finding.warning_details}</p>
                      ))}
                      <ReferenceLinksList links={collectReferenceLinks(result)} />
                      {investigation.original_comparison && (
                        <details open>
                          <summary>Original citation compared with retrieved metadata</summary>
                          <table className="w-full text-left">
                            <thead><tr><th>Field</th><th>Cited</th><th>Retrieved</th><th>Result</th></tr></thead>
                            <tbody>{investigation.original_comparison.fields.filter(field => field.status !== 'not_cited').map(field => (
                              <tr key={field.field}>
                                <td>{field.field}</td>
                                <td>{Array.isArray(field.cited) ? field.cited.join(', ') : String(field.cited ?? '—')}</td>
                                <td>{Array.isArray(field.actual) ? field.actual.join(', ') : String(field.actual ?? 'Not reported')}</td>
                                <td>{({ confirmed: 'Confirmed', different: 'Different', unknown: 'Not confirmed' })[field.status] || field.status}</td>
                              </tr>
                            ))}</tbody>
                          </table>
                        </details>
                      )}
                      {investigation.retrieved_at && <p>Evidence recorded: {new Date(investigation.retrieved_at).toLocaleString()}</p>}
                      {(investigation.sources || []).length > 0 && (
                        <details>
                          <summary>Database evidence</summary>
                          <ul>
                            {investigation.sources.map(source => (
                              <li key={source.database}>
                                {source.label || source.database}: {databaseStatusLabel(source.status)}
                                {source.reason ? ` — ${source.reason}` : ''}
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                    </>}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {history.status === 'loading' && (
        <p className="mt-3 text-xs" style={{ color: 'var(--color-text-muted)' }}>Loading investigation history…</p>
      )}
      {history.status === 'failed' && (
        <p className="mt-3 text-xs" style={{ color: 'var(--color-text-muted)' }}>{history.message}</p>
      )}
      {history.items.length > 0 && (
        <details className="mt-3 text-xs">
          <summary>Investigation history ({history.items.length})</summary>
          <ul className="mt-2 space-y-2">
            {history.items.map(item => {
              const evidence = item.evidence || {}
              const comparison = evidence.comparison || {}
              const candidate = evidence.selected_suggestion || {}
              return (
                <li key={item.id} className="rounded p-2" style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}>
                  <p>
                    {({ saved: 'Original citation confirmed', recorded: 'Investigation recorded', reference_changed: 'Reference changed during investigation' })[item.decision] || item.decision}
                    {item.created_at ? ` · ${new Date(item.created_at).toLocaleString()}` : ''}
                  </p>
                  {candidate.title && <p>Candidate: {candidate.title}</p>}
                  {evidence.matched_database && <p>Matched source: {evidence.matched_database}</p>}
                  {evidence.source_url && <ReferenceLinksList links={[{ type: 'source', url: evidence.source_url }]} summary="Retrieved source" />}
                  {(comparison.fields || []).some(field => field.status !== 'not_cited') && (
                    <details className="mt-1">
                      <summary>Field comparison</summary>
                      <table className="w-full text-left mt-1">
                        <thead><tr><th>Field</th><th>Cited</th><th>Retrieved</th><th>Result</th></tr></thead>
                        <tbody>{comparison.fields.filter(field => field.status !== 'not_cited').map(field => (
                          <tr key={field.field}>
                            <td>{field.field}</td>
                            <td>{Array.isArray(field.cited) ? field.cited.join(', ') : String(field.cited ?? '—')}</td>
                            <td>{Array.isArray(field.actual) ? field.actual.join(', ') : String(field.actual ?? 'Not reported')}</td>
                            <td>{({ confirmed: 'Confirmed', different: 'Different', unknown: 'Not confirmed' })[field.status] || field.status}</td>
                          </tr>
                        ))}</tbody>
                      </table>
                    </details>
                  )}
                </li>
              )
            })}
          </ul>
        </details>
      )}
    </div>
  )
}


function isAuthenticationIssue(issue) {
  if (!issue) return false
  if (
    issue.requires_authentication
    || issue.warning_type === 'authentication'
    || issue.error_type === 'authentication'
  ) return true

  // Older saved results can contain a title mismatch produced from a login
  // interstitial before the backend classified authentication explicitly.
  // Infer only from the fetched "actual" title, never from a hostname.
  if (issue.error_type !== 'title' && issue.warning_type !== 'title') return false
  const details = String(issue.error_details || issue.warning_details || '')
  const parsedActual = details.match(/\bactual\s*:\s*([^\r\n]+)/i)?.[1] || ''
  const actualTitle = String(issue.actual_value || parsedActual).trim()
  return /\b(?:sign[ -]?in|log[ -]?in|shibboleth|authentication(?:\s+request)?|loading|wird\s+geladen|chargement|cargando|caricamento|laden)\b/i.test(actualTitle)
}


export function ReferenceRowActions({
                                      reference,
                                      displayIndex,
                                      selectedCheckId,
                                      onSuggest,
                                      onRemove,
                                      onReverify,
                                      onReverifyAllDatabases,
                                      onMoveReviewList,
                                      referenceLists = [],
                                      searchOperation = null,
                                      onCancelReferenceSearch,
                                      onEditMetadata,
                                      onRestoreExtractedMetadata,
                                      // Per-action busy flags keep row operations independent.
                                      // globalBusy blocks per-row actions while Add or Restore
                                      // changes the reference collection.
                                      reverifyBusy = false,
                                      reverifyAction = null,
                                      suggestBusy = false,
                                      removeBusy = false,
                                      moveBusy = false,
                                      globalBusy = false,
                                    }) {
  const referenceAuthors = Array.isArray(reference?.authors)
    ? reference.authors
    : reference?.authors
      ? [reference.authors]
      : []
  const authorNames = referenceAuthors
      .map(author => {
        if (typeof author === 'string') return author
        if (!author || typeof author !== 'object') return ''
        return author.name || [author.givenName, author.familyName].filter(Boolean).join(' ')
      })
      .filter(Boolean)
  const makeDraft = () => ({
    title: reference?.title || '',
    authors: authorNames.length ? authorNames : [''],
    year: reference?.year == null ? '' : String(reference.year),
    venue: reference?.venue || reference?.journal || '',
    // The row also shows the identifiers of its match, which are not part of the citation.
    doi: citedSnapshot(reference)?.doi || '',
    arxiv_id: citedSnapshot(reference)?.arxiv_id || '',
    cited_url: reference?.cited_url || reference?.url || '',
  })
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(makeDraft)
  const [saving, setSaving] = useState(false)
  const [authStep, setAuthStep] = useState('idle')
  const [authError, setAuthError] = useState(null)
  const fieldStyle = {
    borderColor: 'var(--color-border)',
    background: 'var(--color-bg-secondary)',
    color: 'var(--color-text-primary)',
  }
  const openEditor = () => {
    setDraft(makeDraft())
    setEditing(true)
  }
  const updateAuthor = (authorIndex, value) => {
    setDraft(current => ({
      ...current,
      authors: current.authors.map((author, index) => index === authorIndex ? value : author),
    }))
  }
  const removeAuthor = (authorIndex) => {
    setDraft(current => ({
      ...current,
      authors: current.authors.length > 1
        ? current.authors.filter((_, index) => index !== authorIndex)
        : [''],
    }))
  }
  const saveMetadata = async (event) => {
    event.preventDefault()
    setSaving(true)
    try {
      const updated = await onEditMetadata?.(reference, displayIndex, {
        ...draft,
        authors: draft.authors.map(author => author.trim()).filter(Boolean),
        year: draft.year.trim() || null,
      })
      if (updated) setEditing(false)
    } finally {
      setSaving(false)
    }
  }
  // Match Settings panel button styling — pill, subtle border, hover lift.
  const baseStyle = {
    border: '1px solid var(--color-border)',
    background: 'var(--color-bg-primary)',
    color: 'var(--color-text-secondary)',
    transition: 'background 120ms ease, color 120ms ease, border-color 120ms ease',
  }
  const activeOperation = ['queued', 'running', 'cancelling'].includes(searchOperation?.status)
  // Disabled controls need a visible state too: ordinary re-verification is a
  // background operation, so it does not leave a local `reverifyBusy` flag
  // set while it runs.
  const styleFor = (busy) => ({
    ...baseStyle,
    opacity: (busy || activeOperation || !selectedCheckId || globalBusy) ? 0.55 : 1,
  })
  const activeSearch = activeOperation && searchOperation?.operation_type === 'search-all'
  const activeVerification = activeOperation && searchOperation?.operation_type !== 'search-all'
  const reviewList = getReviewList(reference)
  const databaseSearchWaiting = activeSearch && ['queued', 'running'].includes(searchOperation?.status)
  const databaseSources = (() => {
    const sourceMap = searchOperation?.sources || {}
    const configured = Array.isArray(searchOperation?.configured_sources)
      ? searchOperation.configured_sources
      : []
    const listed = configured.map(source => ({
      ...source,
      status: activeSearch ? 'waiting' : 'not_searched',
      ...(sourceMap[source.database] || {}),
    }))
    const configuredNames = new Set(configured.map(source => source.database))
    return [
      ...listed,
      ...Object.values(sourceMap).filter(source => !configuredNames.has(source.database)),
    ]
  })()
  const disableFor = (busy) => busy || moveBusy || activeOperation || !selectedCheckId || globalBusy || editing
  const searchingAll = reverifyBusy && reverifyAction === 'all-databases'
  const savingEdit = reverifyBusy && reverifyAction === 'manual-edit'
  const restoringExtracted = reverifyBusy && reverifyAction === 'restore-extracted'
  const verifyingAuthenticated = reverifyBusy && reverifyAction === 'authenticated'
  const authIssue = [...(reference?.warnings || []), ...(reference?.errors || [])]
    .find(isAuthenticationIssue)
  const authenticationUrl = authIssue?.authentication_url || reference?.cited_url || reference?.url

  const beginAuthentication = async () => {
    if (!authenticationUrl) return
    setAuthError(null)
    setAuthStep('opening')
    try {
      await beginAuthenticatedSourceSession(authenticationUrl)
      setAuthStep('waiting')
    } catch (error) {
      setAuthError(error?.response?.data?.detail || error?.message || 'Could not open the sign-in browser.')
      setAuthStep('idle')
    }
  }

  const finishAuthentication = async () => {
    if (!authenticationUrl) return
    setAuthError(null)
    setAuthStep('checking')
    try {
      await completeAuthenticatedSourceSession(authenticationUrl)
      const updated = await onReverify(reference, displayIndex, {
        use_authenticated_browser: true,
      })
      setAuthStep(updated ? 'done' : 'waiting')
    } catch (error) {
      setAuthError(error?.response?.data?.detail || error?.message || 'The source still requires sign-in.')
      setAuthStep('waiting')
    }
  }
  return (
      <div className="px-4 pb-3 pt-1 text-xs" aria-busy={(reverifyBusy || moveBusy || activeOperation) || undefined}>
        <div className="flex flex-wrap gap-1.5">
          {authIssue && authenticationUrl && (
              <button
                  type="button"
                  onClick={authStep === 'waiting' ? finishAuthentication : beginAuthentication}
                  disabled={disableFor(reverifyBusy) || ['opening', 'checking'].includes(authStep)}
                  className="px-2.5 py-1 rounded-md font-medium"
                  style={{
                    ...styleFor(reverifyBusy || ['opening', 'checking'].includes(authStep)),
                    color: 'var(--color-accent)',
                    borderColor: 'var(--color-accent)',
                  }}
                  title="Sign in through a local browser session and retry this cited URL"
              >
                {authStep === 'opening'
                  ? 'Opening sign-in...'
                  : authStep === 'waiting'
                    ? "I've signed in - retry"
                    : authStep === 'checking' || verifyingAuthenticated
                      ? 'Checking access...'
                      : 'Sign in and retry'}
              </button>
          )}
          <button
              type="button"
              onClick={() => activeSearch
                ? onCancelReferenceSearch?.(searchOperation)
                : onReverifyAllDatabases?.(reference, displayIndex)}
              disabled={activeVerification || searchOperation?.status === 'cancelling' || reverifyBusy || moveBusy || !selectedCheckId || globalBusy || editing}
              className="px-2.5 py-1 rounded-md font-medium"
              style={styleFor(reverifyBusy)}
              title={activeSearch ? 'Cancel this database search'
                : reviewList === 'automated' ? 'Search every configured database using the saved citation'
                  : 'Search every configured database and return this reference to References'}
          >
            {searchOperation?.status === 'cancelling'
              ? 'Cancelling…'
              : activeSearch
                ? 'Cancel search'
                : searchingAll ? 'Searching all DBs…' : 'Search all DBs'}
          </button>
          {onMoveReviewList && (
            <select
              aria-label="Move reference to list"
              value=""
              onChange={event => onMoveReviewList(reference, displayIndex, event.target.value)}
              disabled={disableFor(reverifyBusy || suggestBusy || removeBusy)}
              className="px-2.5 py-1 rounded-md font-medium"
              style={styleFor(moveBusy)}
            >
              <option value="" disabled>{moveBusy ? 'Moving…' : 'Move to…'}</option>
              {referenceLists.filter(list => list.id !== reviewList)
                .map(list => <option key={list.id} value={list.id}>{list.name}</option>)}
              {reviewList !== 'automated' && <option value="unverified">Unverified</option>}
            </select>
          )}
          <button
              type="button"
              onClick={openEditor}
              disabled={disableFor(reverifyBusy) || !onEditMetadata}
              className="px-2.5 py-1 rounded-md font-medium"
              style={styleFor(reverifyBusy)}
              title="Edit the extracted title, authors, year, venue, and identifiers, then verify the changes"
          >
            {savingEdit ? 'Saving edit…' : 'Edit metadata'}
          </button>
          {reference?.manual_edit?.original && (
              <button
                  type="button"
                  onClick={() => onRestoreExtractedMetadata?.(reference, displayIndex)}
                  disabled={disableFor(reverifyBusy)}
                  className="px-2.5 py-1 rounded-md font-medium"
                  style={styleFor(reverifyBusy)}
                  title="Restore the metadata originally extracted from the document and verify it again"
              >
                {restoringExtracted ? 'Restoring…' : 'Undo metadata edit'}
              </button>
          )}
          <button
              type="button"
              onClick={() => onSuggest?.(reference, displayIndex)}
              disabled={disableFor(suggestBusy) || !onSuggest}
              className="px-2.5 py-1 rounded-md font-medium"
              style={styleFor(suggestBusy)}
              title="Search for real papers that may match this citation"
          >
            {suggestBusy ? '…' : 'Suggest alternative'}
          </button>
          <button
              type="button"
              onClick={() => onRemove?.(reference, displayIndex)}
              disabled={disableFor(removeBusy) || !onRemove}
              className="px-2.5 py-1 rounded-md font-medium"
              style={{
                ...styleFor(removeBusy),
                color: 'var(--sv-tag-red)',
                borderColor: 'var(--color-error, #ef4444)55',
              }}
              title="Remove this reference from the check"
          >
            {removeBusy ? '…' : 'Remove'}
          </button>
        </div>
        {activeVerification && (
          <div
            className="mt-2 flex items-center gap-1.5"
            role="status"
            aria-live="polite"
            style={{ color: 'var(--color-text-muted)' }}
          >
            <LoadingSpinner className="h-3.5 w-3.5" />
            {searchOperation?.status === 'queued' ? 'Verification queued…' : 'Re-verifying…'}
          </div>
        )}
        {authStep === 'waiting' && !authError && (
          <div className="mt-2" style={{ color: 'var(--color-text-muted)' }}>
            Complete sign-in in the browser window, then click "I've signed in - retry".
          </div>
        )}
        {authError && (
          <div className="mt-2" style={{ color: 'var(--color-error, #ef4444)' }}>
            {authError}
          </div>
        )}
        {searchOperation?.operation_type === 'search-all' && (
          <div
            className="mt-2 rounded-md p-2"
            style={{ border: '1px solid var(--color-border)', background: 'var(--color-bg-tertiary)' }}
          >
            <div className="flex items-center justify-between gap-2">
              <span
                aria-label={databaseSearchWaiting ? 'Database search in progress' : undefined}
                aria-live={databaseSearchWaiting ? 'polite' : undefined}
                className="flex items-center gap-1.5 font-semibold"
                role={databaseSearchWaiting ? 'status' : undefined}
                style={{ color: 'var(--color-text-primary)' }}
              >
                {databaseSearchWaiting && <LoadingSpinner />}
                {searchOperation.status === 'cancelling'
                  ? 'Cancelling database search'
                  : activeSearch
                    ? 'Searching databases'
                    : searchOperation.status === 'completed'
                      ? 'Database search complete'
                      : searchOperation.status === 'cancelled'
                        ? 'Database search cancelled'
                        : 'Database search failed'}
              </span>
              {searchOperation.duration_ms != null && (
                <span style={{ color: 'var(--color-text-muted)' }}>{(searchOperation.duration_ms / 1000).toFixed(1)}s</span>
              )}
            </div>
            {databaseSources.length > 0 && (
              <details className="mt-2">
                <summary
                  className="cursor-pointer select-none font-medium"
                  style={{ color: 'var(--color-text-secondary)' }}
                >
                  Database results ({databaseSources.length})
                </summary>
                <ul className="mt-2 space-y-1.5">
                  {databaseSources.map(source => {
                    const candidate = source.candidate || {}
                    const authors = candidateAuthorText(candidate)
                    const corporateContributors = Array.isArray(candidate.corporate_contributors)
                      ? candidate.corporate_contributors.filter(Boolean).join(', ')
                      : ''
                    const candidateLinks = collectCandidateLinks(candidate)
                    const hasOverview = Boolean(
                      candidate.title || authors || corporateContributors || candidate.year || candidateLinks.length,
                    )
                    return (
                      <li
                        key={source.database}
                        className="rounded-md px-2 py-1.5"
                        style={{ background: 'var(--color-bg-secondary)', border: '1px solid var(--color-border)' }}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <span className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
                            {source.label || source.database}
                          </span>
                          <span
                            className={`flex flex-shrink-0 items-center gap-1 ${source.status === 'waiting' ? 'motion-safe:animate-pulse' : ''}`}
                            style={{ color: databaseStatusColor(source.status) }}
                          >
                            {source.status === 'searching' && <LoadingSpinner className="h-3 w-3" />}
                            {databaseStatusLabel(source.status)}
                          </span>
                        </div>
                        {hasOverview && (
                          <div className="mt-1 space-y-0.5" style={{ color: 'var(--color-text-muted)' }}>
                            {candidate.title && (
                              <div style={{ color: 'var(--color-text-secondary)' }}>{candidate.title}</div>
                            )}
                            {(authors || candidate.year) && (
                              <div>{[authors, candidate.year].filter(Boolean).join(' · ')}</div>
                            )}
                            {corporateContributors && (
                              <div>Corporate contributor: {corporateContributors}</div>
                            )}
                            <ReferenceLinksList links={candidateLinks} summary="Links" className="mt-1" />
                          </div>
                        )}
                        {source.reason && (
                          <div className="mt-1" style={{ color: 'var(--color-text-muted)' }}>
                            {source.reason}
                          </div>
                        )}
                      </li>
                    )
                  })}
                </ul>
              </details>
            )}
            {searchOperation.error_message && (
              <div className="mt-1.5" style={{ color: searchOperation.status === 'cancelled' ? 'var(--color-text-muted)' : 'var(--color-error)' }}>
                {searchOperation.error_message}
              </div>
            )}
          </div>
        )}
        {reference?.manual_edit?.original && !editing && (
            <div className="mt-2" style={{ color: 'var(--color-text-muted)' }}>
              Edited by user
              {(reference.manual_edit.edited_fields || []).length > 0
                ? ` · ${reference.manual_edit.edited_fields.join(', ')}`
                : ''}
            </div>
        )}
        {editing && (
            <form
                onSubmit={saveMetadata}
                className="mt-3 p-3 rounded-md space-y-3"
                style={{ border: '1px solid var(--color-border)', background: 'var(--color-bg-tertiary)' }}
            >
              <div className="font-semibold" style={{ color: 'var(--color-text-primary)' }}>
                Edit extracted metadata
              </div>
              <label className="block">
                <span className="block mb-1" style={{ color: 'var(--color-text-muted)' }}>Title</span>
                <input
                    aria-label="Title"
                    className="w-full min-w-0 px-2 py-1.5 rounded border"
                    value={draft.title}
                    onChange={event => setDraft(current => ({ ...current, title: event.target.value }))}
                    style={fieldStyle}
                />
              </label>
              <fieldset>
                <legend className="mb-1" style={{ color: 'var(--color-text-muted)' }}>Authors</legend>
                <div className="space-y-1.5">
                  {draft.authors.map((author, authorIndex) => (
                      <div className="flex min-w-0 gap-1.5" key={`author-${authorIndex}`}>
                        <input
                            aria-label={`Author ${authorIndex + 1}`}
                            className="flex-1 min-w-0 px-2 py-1.5 rounded border"
                            value={author}
                            onChange={event => updateAuthor(authorIndex, event.target.value)}
                            style={fieldStyle}
                        />
                        <button
                            type="button"
                            aria-label={`Remove author ${authorIndex + 1}`}
                            onClick={() => removeAuthor(authorIndex)}
                            className="px-2 rounded"
                            style={baseStyle}
                        >
                          Remove
                        </button>
                      </div>
                  ))}
                </div>
                <button
                    type="button"
                    onClick={() => setDraft(current => ({ ...current, authors: [...current.authors, ''] }))}
                    className="mt-1.5 px-2 py-1 rounded"
                    style={baseStyle}
                >
                  + Add author
                </button>
              </fieldset>
              <div className="grid min-w-0 grid-cols-1 sm:grid-cols-2 gap-2">
                {[
                  ['year', 'Year'],
                  ['venue', 'Venue / publisher'],
                  ['doi', 'DOI'],
                  ['arxiv_id', 'arXiv ID'],
                  ['cited_url', 'URL'],
                ].map(([field, label]) => (
                    <label className={`min-w-0 ${field === 'cited_url' ? 'sm:col-span-2' : ''}`} key={field}>
                      <span className="block mb-1" style={{ color: 'var(--color-text-muted)' }}>{label}</span>
                      <input
                          aria-label={label}
                          inputMode={field === 'year' ? 'numeric' : undefined}
                          className="w-full min-w-0 px-2 py-1.5 rounded border"
                          value={draft[field]}
                          onChange={event => setDraft(current => ({ ...current, [field]: event.target.value }))}
                          style={fieldStyle}
                      />
                    </label>
                ))}
              </div>
              <div style={{ color: 'var(--color-text-muted)' }}>
                Saving verifies these exact values without extracting the document again.
              </div>
              <div className="flex gap-2 justify-end">
                <button
                    type="button"
                    onClick={() => setEditing(false)}
                    disabled={saving}
                    className="px-3 py-1.5 rounded font-medium"
                    style={baseStyle}
                >
                  Cancel
                </button>
                <button
                    type="submit"
                    disabled={saving || !draft.title.trim()}
                    className="px-3 py-1.5 rounded font-medium"
                    style={{
                      background: 'var(--color-accent)',
                      color: '#fff',
                      opacity: (saving || !draft.title.trim()) ? 0.6 : 1,
                    }}
                >
                  {saving ? 'Saving and verifying…' : 'Save and verify'}
                </button>
              </div>
            </form>
        )}
        {reverifyBusy && (
            <div
                role="status"
                aria-live="polite"
                className="mt-2 flex items-center gap-2"
                style={{ color: 'var(--color-text-muted)' }}
            >
              <svg
                  aria-hidden="true"
                  className="animate-spin h-3.5 w-3.5 shrink-0"
                  fill="none"
                  viewBox="0 0 24 24"
                  style={{ color: 'var(--color-accent)' }}
              >
                <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
              </svg>
              <span>
            {searchingAll
                ? 'Searching every configured database for this reference…'
                : savingEdit
                  ? 'Saving the edited metadata, then verifying it…'
                  : restoringExtracted
                    ? 'Restoring the originally extracted metadata, then verifying it…'
                    : 'Verifying this reference…'}
          </span>
            </div>
        )}
      </div>
  )
}


