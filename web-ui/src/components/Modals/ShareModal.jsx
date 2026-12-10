import { useEffect, useMemo, useState } from 'react'
import { exportCheckFile, exportBatchFile } from '../../utils/api'
import ShareAnimationCanvas from './ShareAnimationCanvas'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import { buildReferenceSummary, getReviewList } from '../../utils/referenceStatus'
import { filterIssuesForStyle } from '../../utils/formatters'

function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = filename
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

const safeName = (t) => (t || 'sourceverifier-report').replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 80).replace(/^-+|-+$/g, '') || 'sourceverifier-report'

const FORMATS = [
  { id: 'html', label: 'HTML', ext: 'html', hint: 'Self-contained webpage' },
  { id: 'pdf', label: 'PDF', ext: 'pdf', hint: 'Print-ready document' },
  { id: 'md', label: 'Markdown', ext: 'md', hint: 'LLM-ingestible text' },
  { id: 'docx', label: 'Word', ext: 'docx', hint: 'Editable .docx' },
]

const BUILT_IN_LIST_IDS = new Set(['further_checks', 'could_not_find'])

export default function ShareModal({ checkId, batchId, title, onClose }) {
  const isBatch = !!batchId
  const checkStore = useCheckStore()
  const selectedCheck = useHistoryStore((s) => s.selectedCheck)
  const selectedBatch = useHistoryStore((s) => s.selectedBatch)
  const customLists = useMemo(() => {
    const checks = isBatch
      ? (selectedBatch?.batch_id === batchId ? selectedBatch.checks || [] : [])
      : (selectedCheck?.id === checkId ? [selectedCheck] : [])
    const lists = checks.flatMap((check) => (check.reference_lists || []).map((list) => ({
      ...list, paper: check.paper_title || `Check ${check.id}`,
    })))
      .filter((list) => !BUILT_IN_LIST_IDS.has(list.id))
    const uniqueLists = [...new Map(lists.map((list) => [list.id, list])).values()]
    return uniqueLists.map((list) => ({
      ...list,
      label: uniqueLists.some((other) => other.id !== list.id && other.name === list.name)
        ? `${list.name} (${list.paper})`
        : list.name,
    }))
  }, [isBatch, selectedBatch, batchId, selectedCheck, checkId])
  const [selectedListIds, setSelectedListIds] = useState(null)
  const selectedLists = selectedListIds === null
    ? null
    : customLists.filter((list) => selectedListIds.includes(list.id)).map((list) => list.id)
  const [isDownloading, setIsDownloading] = useState(false)
  const [fmt, setFmt] = useState('html')
  const [corrections, setCorrections] = useState(false)
  const [error, setError] = useState('')
  const canDownload = !isDownloading && selectedLists?.length !== 0
  // Walkthrough animation control. R23: the canvas now PLAYS ONCE and FREEZES
  // on its final frame (loop=false is its default), so it must STAY MOUNTED —
  // we no longer unmount it after a timer (that blanked the top of the banner).
  // `animKey` forces a fresh canvas mount so the animation re-triggers from
  // frame zero every time the modal opens; ShareModal is conditionally rendered
  // by its parent, so it mounts fresh on every open and `animKey` bumps once
  // per open (close+reopen replays once, then holds). No record/download button:
  // it's a live, self-contained preview.
  const [animKey, setAnimKey] = useState(0)
  useEffect(() => {
    // Mount-only: fires exactly once per open.
    setAnimKey((k) => k + 1)
  }, [])

  // Best-effort summary for the downloadable report and the animation.
  // The animation's reference / warning / error counts MUST equal the numbers
  // the app's Summary bar shows, so they are derived from the very same source
  // of truth (buildReferenceSummary → getEffectiveReferenceStatus), not a
  // separate, looser recompute.
  //
  // R48: the canonical summary is STYLE-AWARE (matching StatsSection/HealthBadge):
  // the active citation style can suppress style-conforming warnings, which moves
  // the verified/warning boundary. We replicate StatsSection's filterIssuesForStyle
  // pass so the summary passed to the export is identical to the report card the
  // user is looking at — that is what removes the export's verified/warning
  // off-by-one (30/8/82% badge vs 29/9/80% export).
  const styleFormat = useStyleStore((s) => s.format)
  const summary = useMemo(() => {
    const savedCheck = selectedCheck?.id === checkId ? selectedCheck : null
    const currentCheck = checkStore.currentCheckId === checkId ? checkStore : null
    const rawRefs = savedCheck?.results ?? currentCheck?.references ?? []
    // The share dialog only opens on a finished check, so treat it as complete
    // (respect an explicit status if one is present on the selected check).
    const rawStatus = (savedCheck?.status || currentCheck?.status || '').toLowerCase()
    const isComplete = rawStatus ? !['in_progress', 'pending', 'checking', 'queued', 'processing', 'started'].includes(rawStatus) : true
    // Style-filter each ref's issues exactly as StatsSection does before counting.
    const refs = (Array.isArray(rawRefs) ? rawRefs : []).map((r) => {
      if (!r) return r
      const fe = filterIssuesForStyle(r.errors, r, styleFormat)
      const fw = filterIssuesForStyle(r.warnings, r, styleFormat)
      if (fe === r.errors && fw === r.warnings) return r
      return { ...r, errors: fe, warnings: fw }
    })
    // Pull whatever aggregate stats the surface already has so progress totals
    // are honoured; reference buckets are recomputed from the refs themselves.
    const aggregate = savedCheck || currentCheck?.stats || {}
    const s = buildReferenceSummary({ stats: aggregate, references: refs, isComplete })
    const stats = {
      total: s.processedRefs || refs.length,
      verified: s.references.verified,
      warnings: s.references.warnings,
      // Mirror the StatsSection results bar exactly.
      errors: s.references.errors,
    }
    // `canonical` is the full style-aware buildReferenceSummary result handed to
    // the export so the file shows the SAME counts + citation-health % the user
    // sees in the badge / report card.
    // The full report includes filed references, which the app summary excludes.
    const matchesReportScope = refs.length > 0 && refs.every((ref) => getReviewList(ref) === 'automated')
    return { stats, canonical: matchesReportScope ? s : undefined }
  }, [selectedCheck, checkStore, checkId, styleFormat])

  const handleDownload = async () => {
    setIsDownloading(true)
    setError('')
    const minShow = new Promise((r) => setTimeout(r, 1800))
    try {
      const opts = { fmt, corrections }
      if (selectedLists !== null) opts.review_lists = selectedLists
      // R48: hand the FE's canonical (style-aware) summary to the single-check
      // export so its counts + citation-health match the badge / report card.
      // Batch exports aggregate many checks server-side, so they keep the
      // server computation.
      const req = isBatch
        ? exportBatchFile(batchId, opts)
        : exportCheckFile(checkId, { ...opts, summary: selectedLists === null ? summary.canonical : undefined })
      const [res] = await Promise.all([req, minShow])
      const ext = FORMATS.find((f) => f.id === fmt)?.ext || 'html'
      downloadBlob(res.data, `${safeName(title || (isBatch ? 'batch-report' : 'report'))}.${ext}`)
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || 'Export failed')
    } finally {
      setIsDownloading(false)
    }
  }

  const pill = (active) => ({
    background: active ? 'var(--color-accent)' : 'var(--color-bg-secondary)',
    color: active ? '#fff' : 'var(--color-text-primary)',
    borderColor: active ? 'var(--color-accent)' : 'var(--color-border)',
  })

  return (
    <div className="fixed inset-0 z-[1100] flex items-center justify-center p-4"
      style={{ background: 'rgba(0,0,0,0.5)' }} onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()}
        className="w-full rounded-xl overflow-hidden"
        style={{ maxWidth: 580, maxHeight: '92vh', overflowY: 'auto', background: 'var(--color-bg-primary)', border: '1px solid var(--color-border)', boxShadow: '0 20px 60px rgba(0,0,0,0.4)' }}>
        {/* Header */}
        <div className="px-5 pt-5 pb-4 text-center relative" style={{ borderBottom: '1px solid var(--color-border)' }}>
          <button type="button" onClick={onClose} aria-label="Close" className="absolute top-3 right-3 p-1" style={{ color: 'var(--color-text-muted)' }}>
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
          </button>
          <h2 className="text-lg font-bold" style={{ color: 'var(--color-text-primary)' }}>{isBatch ? 'Share batch results' : 'Share results'}</h2>
          <p className="text-sm mt-0.5" style={{ color: 'var(--color-text-muted)' }}>
            Includes the summary, verdict, and selected references.
          </p>
        </div>

        <div className="px-5 py-4 space-y-4">
          {/* Walkthrough video — the animated summary for THIS check, shown in
              the download banner (auto-generated per check, reflects its real
              per-article numbers — identical to the Summary bar). No record /
              download button: it's a live preview. R23: plays ONCE and then
              FREEZES on its final frame, and STAYS MOUNTED so the top never
              blanks. `animKey` remounts the canvas on each open so the
              animation restarts from frame zero (close+reopen replays once,
              then holds). */}
          {!isBatch && summary.stats.total > 0 && (
            <ShareAnimationCanvas
              key={animKey}
              title={title}
              stats={summary.stats}
              height={248}
            />
          )}

          {/* Format selector */}
          <div>
            <div className="text-xs font-medium mb-2" style={{ color: 'var(--color-text-secondary)' }}>Format</div>
            <div className="grid grid-cols-4 gap-2">
              {FORMATS.map((f) => (
                <button key={f.id} type="button" onClick={() => setFmt(f.id)} title={f.hint}
                  className="px-2 py-2 rounded-md text-sm font-medium border text-center transition-colors"
                  style={pill(fmt === f.id)}>
                  {f.label}
                </button>
              ))}
            </div>
          </div>

          <fieldset className="space-y-1.5" disabled={isDownloading}>
            <legend className="sr-only">References to download</legend>
            <label className="flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-primary)' }}>
              <input type="checkbox" checked={selectedListIds === null}
                onChange={(e) => setSelectedListIds(e.target.checked ? null : [])} />
              Full Reference List
            </label>
            {customLists.map((list) => (
              <label key={list.id} className="flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-primary)' }}>
                <input type="checkbox" checked={selectedLists?.includes(list.id) ?? false}
                  onChange={(e) => setSelectedListIds(e.target.checked
                    ? [...(selectedLists || []), list.id]
                    : selectedLists.filter((id) => id !== list.id))} />
                {list.label}
              </label>
            ))}
          </fieldset>

          <label className="flex items-center gap-2 text-sm" style={{ color: 'var(--color-text-primary)' }}>
            <input type="checkbox" checked={corrections} onChange={(e) => setCorrections(e.target.checked)} />
            Include suggested corrections
            <span className="text-xs" style={{ color: 'var(--color-text-muted)' }}>(verified-source fixes)</span>
          </label>

          {isDownloading && (
            <div className="text-xs text-center" style={{ color: 'var(--color-text-muted)' }}>
              Building your {FORMATS.find((f) => f.id === fmt)?.label} report…
            </div>
          )}

          {error && <div className="text-sm" style={{ color: 'var(--color-error)' }}>{error}</div>}
        </div>

        <div className="px-5 py-3 flex justify-end" style={{ borderTop: '1px solid var(--color-border)' }}>
          <button type="button" onClick={handleDownload} disabled={!canDownload}
            className="px-3 py-2 rounded-md text-sm font-medium inline-flex items-center gap-1.5"
            style={{ background: 'var(--color-accent)', color: '#fff', border: 'none', opacity: canDownload ? 1 : 0.6 }}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><polyline points="7 10 12 15 17 10" /><line x1="12" y1="15" x2="12" y2="3" /></svg>
            {isDownloading ? 'Preparing…' : `Download ${FORMATS.find((f) => f.id === fmt)?.label}`}
          </button>
        </div>
      </div>
    </div>
  )
}


