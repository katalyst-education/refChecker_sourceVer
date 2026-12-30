import { useEffect, useMemo, useState, useCallback, useRef } from 'react'
import RecentChecksLink from '../common/RecentChecksLink'
import { useHistoryStore } from '../../stores/useHistoryStore'
import * as api from '../../utils/api'
import { logger } from '../../utils/logger'
import { openExternal } from '../../utils/tauriBridge'
import { DELETES_SOURCE } from '../../utils/uploadFiles'
import ShareModal from '../Modals/ShareModal'
import PresenceAvatars from '../Presence/PresenceAvatars'
import DetailButton from '../Detail/DetailButton'
import { ArrowLeftIcon, ShareIcon } from '../Detail/DetailIcons'
import { failureClassExplanation, failureClassLabel } from '../../utils/failureClasses'
import { LayersIcon } from '../Start/StartIcons'

/**
 * Batch summary view (v0.7.45) — the dedicated MainPanel page that
 * opens when the user clicks a batch row in the sidebar.
 *
 * Surfaces:
 *  - Aggregate counters across every child paper (errors, warnings,
 *    unverified, verified-clean)
 *  - Per-paper row list with status badge and reference issue counts, and an Open button that drills into the standard
 *    check view (preserves selectedBatchId so the per-paper view
 *    shows "← Back to batch")
 *  - Cancel All button for in-progress batches
 *  - Auto-refresh while any child is in_progress so the user sees
 *    progress without manually reloading
 */

const STATUS_COLOR = {
  completed: '#22c55e',
  in_progress: '#3b82f6',
  error: '#ef4444',
  cancelled: '#94a3b8',
  queued: '#94a3b8',
}

// Text on the summary surfaces uses the themed AA colours (tag pairs of the
// detail view); the bright STATUS_COLOR above is only for the status dots.
const TONES = {
  neutral: { text: 'var(--color-text-secondary)' },
  progress: { text: 'var(--sv-primary)' },
  verified: { text: 'var(--sv-tag-green)', tint: 'var(--sv-success-bg)' },
  error: { text: 'var(--sv-tag-red)', tint: 'var(--sv-deleted-bg)' },
  warning: { text: 'var(--sv-tag-yellow)', tint: 'var(--sv-warning-bg)' },
  unverified: { text: 'var(--sv-gray-80)', tint: 'var(--sv-border-subtle-00)' },
  muted: { text: 'var(--color-text-muted)' },
}

const isCleanPaper = (c) => c.status === 'completed' && c.total_refs > 0
  && c.refs_verified === c.total_refs
  && !c.errors_count && !c.warnings_count && !c.unverified_count

// Hoisted to module scope: a pure presentational chip that reads everything
// from props (no closure over component state). Defining it inside the render
// body re-creates the component type every render — which React Compiler flags
// and which remounts the subtree on each render.
function Chip({ label, value, tone, active, onClick, title }) {
  const { text, tint } = TONES[tone]
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      className="px-3 py-1.5 rounded-md border text-xs transition-all"
      style={{
        borderColor: active ? text : 'var(--color-border)',
        background: active ? tint : 'var(--color-bg-secondary)',
        color: active ? text : 'var(--color-text-primary)',
        cursor: onClick ? 'pointer' : 'default',
        fontWeight: active ? 600 : 500,
      }}
    >
      <span style={{ color: text }}>{label}</span>
      <span className="ml-2 font-mono" style={{ color: active ? text : 'var(--color-text-primary)' }}>{value}</span>
    </button>
  )
}

export default function BatchSummaryView() {
  const selectedBatch = useHistoryStore(s => s.selectedBatch)
  const isLoadingBatch = useHistoryStore(s => s.isLoadingBatch)
  const batchError = useHistoryStore(s => s.batchError)
  const selectedBatchId = useHistoryStore(s => s.selectedBatchId)
  const selectBatch = useHistoryStore(s => s.selectBatch)
  const refreshBatch = useHistoryStore(s => s.refreshBatch)
  const openBatchChild = useHistoryStore(s => s.openBatchChild)
  const [isCancelling, setIsCancelling] = useState(false)
  // Papers a "Delete all" could not delete, for the batch it was started in.
  const [deleteProblem, setDeleteProblem] = useState(null)
  const [filter, setFilter] = useState('all') // all | error | warning | unverified | in_progress | completed
  const [showShare, setShowShare] = useState(false)
  // R26: teams the current user can share this batch with, and the team the
  // batch is currently shared with (from the summary). Empty when not in
  // multi-user mode, which hides the control entirely.
  const [myTeams, setMyTeams] = useState([])
  const [sharedTeamId, setSharedTeamId] = useState(null)
  const [shareBusy, setShareBusy] = useState(false)

  const batchId = selectedBatch?.batch_id
  const checks = useMemo(() => selectedBatch?.checks || [], [selectedBatch?.checks])

  // Per-status aggregates. Walks every child once.
  const agg = useMemo(() => {
    let total = 0, completed = 0, inProgress = 0, errored = 0, cancelled = 0
    let totalRefs = 0, errorsRefs = 0, warningsRefs = 0, unverifiedRefs = 0, verifiedRefs = 0
    for (const c of checks) {
      total += 1
      if (c.status === 'in_progress') inProgress += 1
      else if (c.status === 'completed') completed += 1
      else if (c.status === 'error') errored += 1
      else if (c.status === 'cancelled') cancelled += 1
      totalRefs += c.total_refs || 0
      errorsRefs += c.errors_count || 0
      warningsRefs += c.warnings_count || 0
      unverifiedRefs += c.unverified_count || 0
      verifiedRefs += c.refs_verified || 0
    }
    return { total, completed, inProgress, errored, cancelled, totalRefs, errorsRefs, warningsRefs, unverifiedRefs, verifiedRefs }
  }, [checks])

  // R26: sync the locally-tracked shared team from the batch summary. The
  // summary's team_id is null for an unshared batch.
  useEffect(() => {
    setSharedTeamId(selectedBatch?.team_id ?? null)
  }, [selectedBatch?.team_id, batchId])

  // R26: load the teams the user can share with. Soft-fails (and stays empty)
  // in single-user mode where /api/teams returns nothing actionable.
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const resp = await api.getTeams()
        if (!cancelled) setMyTeams(resp.data?.teams || [])
      } catch {
        if (!cancelled) setMyTeams([])
      }
    })()
    return () => { cancelled = true }
  }, [batchId])

  const handleShareWithTeam = useCallback(async (teamIdRaw) => {
    if (!batchId) return
    const teamId = Number(teamIdRaw) || 0 // 0 == unshare
    setShareBusy(true)
    try {
      await api.shareBatchWithTeam(batchId, teamId)
      // The reader may have moved on meanwhile: update this batch's data
      // only, never the selection.
      if (useHistoryStore.getState().selectedBatchId === batchId) setSharedTeamId(teamId || null)
      // Refresh so the summary + child rows reflect the new team_id.
      await refreshBatch(batchId)
    } catch (e) {
      logger.warning?.('BatchSummary', 'shareBatchWithTeam failed', e)
    } finally {
      setShareBusy(false)
    }
  }, [batchId, refreshBatch])

  // v0.7.57: fan out a `refchecker:check-completed` window event
  // when a poll detects new completions. The 16-WS cap (v0.7.44)
  // means only a handful of children dispatch this themselves; for
  // 800-paper batches the SeenReferencesView library tab would never
  // refresh because 784 child completions were invisible. Now the
  // poll fires the event whenever agg.completed climbs, so the
  // library refreshes through the existing listener (no extra wiring).
  const prevCompletedRef = useRef(0)
  useEffect(() => {
    if (agg.completed > prevCompletedRef.current) {
      try {
        window.dispatchEvent(new CustomEvent('refchecker:check-completed', {
          detail: { batchId, completed: agg.completed, total: agg.total },
        }))
      } catch { /* SSR guard */ }
    }
    prevCompletedRef.current = agg.completed
  }, [agg.completed, agg.total, batchId])

  // Live refresh while any child is in_progress. Polls the batch
  // detail every 4s. WebSocket multiplex (v0.7.44 capped at 16) means
  // we can't rely on per-child WS for every paper in a 800-strong
  // batch — periodic re-fetch is the catch-all.
  useEffect(() => {
    if (!batchId || agg.inProgress === 0) return
    const id = setInterval(() => {
      refreshBatch(batchId)
    }, 4000)
    return () => clearInterval(id)
  }, [batchId, agg.inProgress, refreshBatch])

  const handleCancelAll = async () => {
    if (!batchId || isCancelling) return
    if (!window.confirm(`Cancel all ${agg.inProgress} in-progress papers in this batch?`)) return
    setIsCancelling(true)
    try {
      await api.cancelBatch(batchId)
      await refreshBatch(batchId)
    } catch (e) {
      logger.error('BatchSummary', 'cancelBatch failed', e)
    } finally {
      setIsCancelling(false)
    }
  }

  // v0.7.47: Cancel + delete in one stroke. The user asked for this so
  // they don't have to do "cancel, wait, confirm delete, wait" when
  // they realise they grabbed the wrong folder.
  const handleCancelAndDelete = async () => {
    if (!batchId || isCancelling) return
    const confirmMsg = agg.inProgress > 0
      ? `Cancel ${agg.inProgress} in-progress AND delete all ${agg.total} papers in this batch? ${DELETES_SOURCE} This can't be undone.`
      : `Delete all ${agg.total} papers in this batch? ${DELETES_SOURCE} This can't be undone.`
    if (!window.confirm(confirmMsg)) return
    setIsCancelling(true)
    setDeleteProblem(null)
    try {
      if (agg.inProgress > 0) {
        try { await api.cancelBatch(batchId) } catch (e) { logger.warning?.('BatchSummary', 'cancelBatch failed', e) }
        await new Promise(r => setTimeout(r, 300))
      }
      // Deleting one-by-one is fine here; even 800 DELETE rows is
      // milliseconds with the timestamp index added in v0.7.46.
      const deleted = []
      for (const c of checks) {
        try {
          await api.deleteCheck(c.id)
          deleted.push(c.id)
        } catch (e) { logger.warning?.('BatchSummary', `delete ${c.id} failed`, e) }
      }
      const failed = checks.length - deleted.length
      // Only papers that are really gone leave the view. The reader stays
      // where they are, unless that is this batch after its last paper or
      // one of the deleted papers.
      const history = useHistoryStore.getState()
      const inThisBatch = history.selectedBatchId === batchId
      history.discardChecks(deleted)
      if (failed) {
        setDeleteProblem({ batchId, text: `Could not delete ${failed} of ${checks.length} ${checks.length === 1 ? 'paper' : 'papers'}. `
          + `${failed === 1 ? 'It is' : 'They are'} still listed. Try again.` })
      } else if (inThisBatch) history.clearSelection()
      history.fetchHistory?.()
    } catch (e) {
      logger.error('BatchSummary', 'cancel+delete failed', e)
    } finally {
      setIsCancelling(false)
    }
  }

  const filteredChecks = useMemo(() => {
    if (filter === 'all') return checks
    return checks.filter(c => {
      if (filter === 'in_progress') return c.status === 'in_progress'
      if (filter === 'completed') return isCleanPaper(c)
      if (filter === 'error') return (c.errors_count || 0) > 0 || c.status === 'error'
      if (filter === 'warning') return (c.warnings_count || 0) > 0
      if (filter === 'unverified') return (c.unverified_count || 0) > 0
      return true
    })
  }, [checks, filter])

  const backToRecentChecks = () => {
    const history = useHistoryStore.getState()
    history.ensureNewRefcheckItem?.()
    history.selectCheck(-1)
  }

  if (isLoadingBatch && !selectedBatch) {
    return (
      <div className="p-6 text-center text-sm flex flex-col items-center gap-2" style={{ color: 'var(--color-text-secondary)' }}>
        <svg aria-hidden="true" className="animate-spin h-5 w-5" fill="none" viewBox="0 0 24 24">
          <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
          <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
        <h1><span role="status">Loading batch…</span></h1>
      </div>
    )
  }
  // Error/timeout escape hatch — previously this returned null, leaving the
  // user on an indefinite "Loading batch…" (if the request hung) or a blank
  // panel (if it failed). Now a failed/timed-out load is recoverable.
  if (!selectedBatch && batchError) {
    return (
      <div className="p-6 text-center text-sm flex flex-col items-center gap-3" style={{ color: 'var(--color-text-secondary)' }}>
        <svg className="w-10 h-10 text-red-400" fill="none" viewBox="0 0 24 24" stroke="currentColor">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
        </svg>
        <h1 style={{ color: 'var(--color-text-primary)' }}>Couldn’t load this batch</h1>
        <p className="text-xs max-w-xs">{batchError}</p>
        <button
          type="button"
          onClick={() => selectedBatchId && selectBatch(selectedBatchId)}
          className="px-3 py-1.5 rounded-md border text-xs transition-all"
          style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-primary)', background: 'var(--color-bg-tertiary)' }}
        >
          Retry
        </button>
        <RecentChecksLink onBack={backToRecentChecks} />
      </div>
    )
  }
  if (!selectedBatch) return null

  return (
    <div className="space-y-3">
      <button type="button" className="no-hover-fx sv-title__back" onClick={backToRecentChecks}>
        <ArrowLeftIcon size={14} /> Recent checks
      </button>
      {/* Header card */}
      <div className="p-3 rounded-lg border" style={{
        borderColor: 'var(--color-border)',
        backgroundColor: 'var(--color-bg-secondary)',
      }}>
        <div className="flex items-start gap-3 flex-wrap">
          <LayersIcon size={24} className="flex-none" style={{ color: 'var(--color-text-secondary)' }} />
          <div className="flex-1 min-w-0">
            <h1 className="text-base font-semibold truncate" style={{ color: 'var(--color-text-primary)' }}>
              {selectedBatch.batch_label || `Batch of ${agg.total} ${agg.total === 1 ? 'paper' : 'papers'}`}
            </h1>
            <div className="text-xs mt-1" style={{ color: 'var(--color-text-secondary)' }}>
              {agg.completed}/{agg.total} completed
              {agg.inProgress > 0 && <span style={{ color: TONES.progress.text }}> · {agg.inProgress} in progress</span>}
              {agg.errored > 0 && <span style={{ color: TONES.error.text }}> · {agg.errored} error{agg.errored === 1 ? '' : 's'}</span>}
              {agg.cancelled > 0 && <span style={{ color: TONES.muted.text }}> · {agg.cancelled} cancelled</span>}
            </div>
          </div>
          {/* Realtime presence — team members viewing this same batch (#67) */}
          {batchId && <PresenceAvatars roomId={`batch-${batchId}`} />}
          {/* R26: share the whole batch with a team so its members can open it
              live. Hidden unless the user belongs to at least one team. */}
          {myTeams.length > 0 && (
            <label className="inline-flex items-center gap-1.5 text-xs" style={{ color: 'var(--color-text-secondary)' }} title="Share this batch with a team — members can open it and collaborate live">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M17 20h5v-2a4 4 0 00-3-3.87M9 20H4v-2a4 4 0 013-3.87m6-1.13a4 4 0 10-4-4 4 4 0 004 4z" />
              </svg>
              <select
                value={sharedTeamId ?? ''}
                onChange={(e) => handleShareWithTeam(e.target.value)}
                disabled={shareBusy}
                className="text-xs rounded-md px-1.5 py-1"
                style={{ backgroundColor: 'var(--color-bg-primary)', color: 'var(--color-text-primary)', border: '1px solid var(--color-border)' }}
                aria-label="Share batch with team"
              >
                <option value="">Not shared</option>
                {myTeams.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </label>
          )}
          {agg.completed > 0 && (
            <DetailButton kind="primary" icon={ShareIcon} onClick={() => setShowShare(true)}
              title="Export one report for this batch — overview plus each paper (HTML, PDF, Markdown or Word)">
              Share batch
            </DetailButton>
          )}
          {agg.inProgress > 0 && (
            <button
              onClick={handleCancelAll}
              disabled={isCancelling}
              className="px-3 py-1 rounded text-xs font-medium border"
              style={{
                backgroundColor: 'var(--color-error-bg)',
                color: TONES.error.text,
                borderColor: TONES.error.text,
                opacity: isCancelling ? 0.5 : 1,
              }}
              type="button"
              title="Stop the in-progress papers. Completed checks stay."
            >
              {isCancelling ? 'Cancelling…' : `Cancel all (${agg.inProgress})`}
            </button>
          )}
        </div>

        {/* Aggregate counter chips */}
        <div className="flex flex-wrap gap-2 mt-3">
          <Chip label="Total refs" value={agg.totalRefs} tone="neutral" />
          <Chip
            label="Verified clean"
            value={agg.verifiedRefs}
            tone="verified"
            active={filter === 'completed'}
            onClick={() => setFilter(f => f === 'completed' ? 'all' : 'completed')}
            title="Click to show only fully-clean papers"
          />
          <Chip
            label="Errors"
            value={agg.errorsRefs}
            tone="error"
            active={filter === 'error'}
            onClick={() => setFilter(f => f === 'error' ? 'all' : 'error')}
            title="Click to filter to papers with verification errors"
          />
          <Chip
            label="Warnings"
            value={agg.warningsRefs}
            tone="warning"
            active={filter === 'warning'}
            onClick={() => setFilter(f => f === 'warning' ? 'all' : 'warning')}
            title="Click to filter to papers with style-aware warnings (NLM venue abbreviations, author-order diffs, etc.)"
          />
          <Chip
            label="Unverified"
            value={agg.unverifiedRefs}
            tone="unverified"
            active={filter === 'unverified'}
            onClick={() => setFilter(f => f === 'unverified' ? 'all' : 'unverified')}
            title="Click to filter to papers with references the verifier could not resolve"
          />
        </div>

      </div>

      {/* Papers list */}
      <div className="rounded-lg border overflow-hidden" style={{
        borderColor: 'var(--color-border)',
        backgroundColor: 'var(--color-bg-secondary)',
      }}>
        <div
          className="px-3 py-2 text-xs flex items-center justify-between"
          style={{
            background: 'var(--color-bg-tertiary)',
            color: 'var(--color-text-secondary)',
            borderBottom: '1px solid var(--color-border)',
          }}
        >
          <span>
            Showing {filteredChecks.length} of {checks.length} paper{checks.length === 1 ? '' : 's'}
            {filter !== 'all' && <span> · filter: {filter}</span>}
          </span>
          {filter !== 'all' && (
            <button
              onClick={() => setFilter('all')}
              className="underline"
              style={{ color: 'var(--color-text-primary)' }}
            >
              Clear filter
            </button>
          )}
        </div>
        <div style={{ maxHeight: '60vh', overflowY: 'auto' }}>
          {filteredChecks.map(c => {
            const isEmptyPaper = c.status === 'completed' && c.total_refs === 0
            return (
              <div
                key={c.id}
                className="px-3 py-2 flex items-center gap-3 border-b"
                style={{ borderColor: 'var(--color-border)' }}
              >
                {/* Status dot */}
                <span
                  className="inline-block rounded-full flex-shrink-0"
                  style={{
                    width: 8, height: 8,
                    background: STATUS_COLOR[c.status] || '#94a3b8',
                  }}
                  title={c.status}
                />
                {/* Title */}
                <div className="flex-1 min-w-0">
                  <div
                    className="text-sm truncate"
                    style={{ color: 'var(--color-text-primary)' }}
                    title={c.paper_title || c.paper_source}
                  >
                    {c.paper_title || c.paper_source || `Check #${c.id}`}
                  </div>
                  <div className="text-xs mt-0.5 flex flex-wrap gap-2" style={{ color: 'var(--color-text-secondary)' }}>
                    {c.status === 'in_progress' && <span style={{ color: TONES.progress.text }}>checking…</span>}
                    {c.status === 'error' && (
                      <span style={{ color: TONES.error.text }} title={failureClassExplanation(c.failure_class) || undefined}>
                        Failed · {failureClassLabel(c.failure_class)}
                      </span>
                    )}
                    {(c.total_refs || 0) > 0 && <span>{c.total_refs} ref{c.total_refs === 1 ? '' : 's'}</span>}
                    {(c.errors_count || 0) > 0 && <span style={{ color: TONES.error.text }}>{c.errors_count} err</span>}
                    {(c.warnings_count || 0) > 0 && <span style={{ color: TONES.warning.text }}>{c.warnings_count} warn</span>}
                    {(c.unverified_count || 0) > 0 && <span style={{ color: TONES.muted.text }}>{c.unverified_count} unv</span>}
                    {isEmptyPaper && <span>No references found</span>}
                    {isCleanPaper(c) && <span style={{ color: TONES.verified.text }}>✓ clean</span>}
                  </div>
                </div>
                {/* External view + Open buttons (v0.7.57). The
                    external link only appears when paper_source is an
                    http(s) URL — for file/text uploads there's nothing
                    to point at. */}
                {typeof c.paper_source === 'string' && /^https?:\/\//.test(c.paper_source) && (
                  <button
                    onClick={() => openExternal(c.paper_source)}
                    className="text-xs px-2 py-1 rounded border flex-shrink-0"
                    style={{
                      background: 'var(--color-bg-primary)',
                      borderColor: 'var(--color-border)',
                      color: 'var(--color-text-secondary)',
                    }}
                    title={`Open source URL in browser: ${c.paper_source}`}
                  >
                    ↗ Source
                  </button>
                )}
                <button
                  onClick={() => openBatchChild(c.id)}
                  className="text-xs px-3 py-1 rounded border flex-shrink-0"
                  style={{
                    background: 'var(--color-bg-primary)',
                    borderColor: 'var(--color-border)',
                    color: 'var(--color-text-primary)',
                  }}
                  disabled={c.status === 'in_progress' && (c.total_refs || 0) === 0}
                  title="Open this paper's standard check view (back navigation preserved)"
                >
                  Open →
                </button>
              </div>
            )
          })}
          {filteredChecks.length === 0 && (
            <div className="p-6 text-center text-sm" style={{ color: 'var(--color-text-secondary)' }}>
              No papers match this filter.
            </div>
          )}
        </div>
      </div>
      {/* Destructive and rarely needed: a quiet text button below the list,
          confirmed in handleCancelAndDelete, instead of a red header action. */}
      <div className="flex items-center justify-end gap-3">
        {deleteProblem?.batchId === batchId && (
          <p role="alert" className="text-xs" style={{ color: TONES.error.text }}>{deleteProblem.text}</p>
        )}
        <button
          onClick={handleCancelAndDelete}
          disabled={isCancelling}
          className="text-xs underline"
          style={{
            border: 0,
            background: 'none',
            padding: 0,
            color: TONES.neutral.text,
            opacity: isCancelling ? 0.5 : 1,
          }}
          type="button"
          title={agg.inProgress > 0
            ? 'Cancel any in-progress AND delete every paper in this batch from history.'
            : 'Delete every paper in this batch from history.'}
        >
          {isCancelling ? '…' : (agg.inProgress > 0 ? 'Cancel & delete all' : 'Delete all')}
        </button>
      </div>
      {showShare && (
        <ShareModal
          batchId={batchId}
          title={selectedBatch.batch_label || `Batch of ${agg.total} ${agg.total === 1 ? 'paper' : 'papers'}`}
          onClose={() => setShowShare(false)}
        />
      )}
    </div>
  )
}


