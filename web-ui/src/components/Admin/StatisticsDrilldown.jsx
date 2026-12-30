import { useEffect, useMemo, useState } from 'react'
import { getEffectiveReferenceStatus } from '../../utils/referenceStatus'
import { plural } from '../../utils/formatters'
import { Tile } from './StatisticsOverview'
import { formatDuration, formatTime, num } from './statisticsModel'
import { failureClassLabel } from '../../utils/failureClasses'

// Users, papers, sessions and single checks of the Statistics page. These
// views are not drawn in Figma; they keep their structure and take colours and
// shapes from the page (Statistics.scss maps the theme variables used here).

// Status squares mirror the reference strips so a reference looks the same here.
const STATUS_ICONS = {
  error: { square: 'error', label: 'Error' },
  warning: { square: 'warning', label: 'Warning' },
  suggestion: { square: 'warning', label: 'Suggestion' },
  verified: { square: 'verified', label: 'Verified' },
  unverified: { square: 'unverified', label: 'Unverified' },
  checking: { square: 'pending', label: 'Checking' },
}

export function UsersTab({ data, onSelectUser, showInactive, onToggleInactive }) {
  if (!data) return null
  const users = data.users || []
  const counts = data.counts || {}
  const windowed = data.window_days
  // A user with no checks in the window is not necessarily a dead account, so
  // the two cases are labelled differently rather than both reading "0 checks".
  const inactive = users.filter((u) => !u.checks)
  const visible = showInactive ? users : users.filter((u) => u.checks > 0)

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
          {num(counts.active_users)} of {num(counts.total_users)} users active
          {windowed ? ` in the last ${windowed} days` : ''}
          {counts.never_checked_users > 0 && (
            <> · {num(counts.never_checked_users)} have never run a check</>
          )}
          {counts.idle_users > 0 && <> · {num(counts.idle_users)} idle this window</>}
        </p>
        {inactive.length > 0 && (
          <button
            type="button"
            onClick={onToggleInactive}
            className="text-xs px-2 py-1 rounded-lg transition-colors shrink-0"
            style={{ color: 'var(--color-accent)' }}
          >
            {showInactive ? 'Hide' : 'Show'} {num(inactive.length)} inactive
          </button>
        )}
      </div>

      {data.unattributed?.checks > 0 && (
        <p className="text-xs" style={{ color: 'var(--color-text-muted)' }}>
          {num(data.unattributed.checks)} checks are not attributed to a user (recorded before
          sign-in was required, or run in single-user mode).
        </p>
      )}
      {visible.length === 0 && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          {users.length === 0
            ? 'No users yet.'
            : 'Nobody ran a check in this window. Widen the window, or show inactive users.'}
        </p>
      )}
      {visible.map((u) => (
        <button
          key={u.id}
          type="button"
          onClick={() => onSelectUser(u)}
          className="w-full text-left rounded-xl px-4 py-3 transition-colors"
          style={{
            backgroundColor: 'var(--color-bg-primary)',
            border: '1px solid var(--color-border)',
            opacity: u.checks ? 1 : 0.65,
          }}
        >
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div
                className="text-sm font-semibold truncate"
                style={{ color: 'var(--color-text-primary)' }}
              >
                {u.name || u.email || `User ${u.id}`}
                {u.is_admin && (
                  <span
                    className="ml-2 text-xs font-normal px-1.5 py-0.5 rounded"
                    style={{ backgroundColor: 'var(--color-bg-tertiary)' }}
                  >
                    admin
                  </span>
                )}
              </div>
              <div className="text-xs truncate" style={{ color: 'var(--color-text-secondary)' }}>
                {u.email} · via {u.provider} ·{' '}
                {u.never_checked
                  ? `joined ${formatTime(u.created_at)}, never checked`
                  : `last active ${formatTime(u.lifetime_last_check_at || u.last_check_at)}`}
              </div>
            </div>
            <div className="text-right shrink-0">
              <div className="text-sm" style={{ color: 'var(--color-text-primary)' }}>
                {num(u.checks)} {plural(u.checks, 'check')}
              </div>
              <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                {u.checks > 0 ? (
                  <>
                    {num(u.references_checked)} {plural(u.references_checked, 'ref')}
                  </>
                ) : u.never_checked ? (
                  'never used'
                ) : (
                  `${num(u.lifetime_checks)} all time`
                )}
              </div>
            </div>
          </div>
        </button>
      ))}
    </div>
  )
}

/**
 * Papers checked, newest first. One row per paper rather than per check, so a
 * document run five times appears once — the stats shown are its most recent
 * result, which is what "how did this paper do" means after a re-run.
 */
export function PapersTab({ data, onSelectCheck }) {
  if (!data) return null
  const papers = data.papers || []

  return (
    <div className="space-y-2">
      <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
        {num(data.total_papers)} papers
        {data.window_days ? ` in the last ${data.window_days} days` : ' all time'}
        {data.truncated && <> · showing the {num(papers.length)} most recent</>}
      </p>

      {papers.length === 0 && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          No papers have been checked in this window.
        </p>
      )}

      {papers.map((p) => (
        <div
          key={p.paper_id}
          className="rounded-xl px-4 py-3"
          style={{
            backgroundColor: 'var(--color-bg-primary)',
            border: '1px solid var(--color-border)',
          }}
        >
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <button
                type="button"
                onClick={() => onSelectCheck(p.latest_check_id)}
                className="text-sm font-semibold text-left truncate w-full transition-colors"
                style={{ color: 'var(--color-text-primary)' }}
                title={p.title || 'Untitled'}
              >
                {p.title || 'Untitled'}
              </button>
              <div className="text-xs truncate" style={{ color: 'var(--color-text-secondary)' }}>
                {formatTime(p.last_checked_at)}
                {p.checks > 1 && <> · checked {num(p.checks)}×</>}
                {p.checked_by > 1 && <> by {num(p.checked_by)} people</>}
                {p.user && <> · {p.user.name || p.user.email}</>}
                {p.source_type && <> · {p.source_type}</>}
              </div>
              <div className="text-xs mt-1 flex items-center gap-2 flex-wrap">
                {p.status === 'failed' ? (
                  <span style={{ color: 'var(--color-error)' }}>
                    failed{p.failure_class ? ` (${failureClassLabel(p.failure_class)})` : ''}
                  </span>
                ) : (
                  <>
                    <span style={{ color: 'var(--color-text-secondary)' }}>
                      {num(p.total_refs)} {plural(p.total_refs, 'ref')}
                    </span>
                    <span style={{ color: 'var(--color-success)' }}>
                      {num(p.refs_verified)} verified
                    </span>
                    {p.errors > 0 && (
                      <span style={{ color: 'var(--color-error)' }}>{num(p.errors)} {plural(p.errors, 'error')}</span>
                    )}
                    {p.warnings > 0 && (
                      <span style={{ color: 'var(--color-warning)' }}>
                        {num(p.warnings)} {plural(p.warnings, 'warning')}
                      </span>
                    )}
                  </>
                )}
              </div>
            </div>

            <div className="shrink-0 flex items-center gap-2">
              {/* Uploads and pasted text have no public URL, so no dead link is shown. */}
              {p.url && (
                <a
                  href={p.url}
                  target="_blank"
                  rel="noreferrer"
                  className="text-xs px-2 py-1 rounded-lg transition-colors"
                  style={{ color: 'var(--color-accent)' }}
                  title={p.url}
                >
                  source ↗
                </a>
              )}
              <button
                type="button"
                onClick={() => onSelectCheck(p.latest_check_id)}
                className="text-xs px-2 py-1 rounded-lg transition-colors"
                style={{ color: 'var(--color-accent)' }}
              >
                details
              </button>
            </div>
          </div>
        </div>
      ))}
    </div>
  )
}

export function SessionsTab({ sessions, loading, onSelectCheck, onBack, user }) {
  return (
    <div className="space-y-3">
      <button
        type="button"
        onClick={onBack}
        className="text-xs px-2 py-1 -ml-2 rounded-lg transition-colors"
        style={{ color: 'var(--color-accent)' }}
      >
        ← Back to users
      </button>
      <div>
        <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text-primary)' }}>
          {user?.name || user?.email || `User ${user?.id}`}
        </h2>
        <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
          {user?.email}
        </p>
      </div>

      {loading && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          Loading sessions…
        </p>
      )}

      {!loading && sessions?.length === 0 && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          This user has not run any checks in this window.
        </p>
      )}

      {sessions?.map((s, i) => (
        <div
          key={`${s.started_at}-${i}`}
          className="rounded-xl p-3"
          style={{
            backgroundColor: 'var(--color-bg-primary)',
            border: '1px solid var(--color-border)',
          }}
        >
          <div className="flex items-center justify-between gap-3 mb-2">
            <div className="text-sm font-medium" style={{ color: 'var(--color-text-primary)' }}>
              {formatTime(s.started_at)}
            </div>
            <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
              {formatDuration(s.duration_seconds)} · {num(s.checks)} {plural(s.checks, 'paper')} ·{' '}
            </div>
          </div>
          <div className="space-y-1">
            {s.items?.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => onSelectCheck(c.id)}
                className="w-full text-left px-2 py-1.5 rounded-lg text-xs flex items-center justify-between gap-2 transition-colors"
                style={{ color: 'var(--color-text-primary)' }}
              >
                <span className="truncate">
                  {c.paper_title || c.paper_source || `Check ${c.id}`}
                </span>
                <span className="shrink-0" style={{ color: 'var(--color-text-secondary)' }}>
                  {num(c.total_refs)} {plural(c.total_refs, 'ref')}
                </span>
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * "updated 12s ago", ticking on its own so the age stays honest between the
 * 30-second polls rather than freezing at whatever it read on the last render.
 */
export function LastUpdated({ at, refreshing }) {
  // The current time is state advanced by a timer, not read during render:
  // reading the clock while rendering makes the output depend on when React
  // happens to re-run the component.
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 5000)
    return () => clearInterval(id)
  }, [])

  const label = useMemo(() => {
    if (refreshing) return 'updating…'
    if (!at) return ''
    const seconds = Math.max(0, Math.round((now - at) / 1000))
    if (seconds < 10) return 'updated just now'
    if (seconds < 60) return `updated ${seconds}s ago`
    const minutes = Math.floor(seconds / 60)
    return minutes < 60 ? `updated ${minutes}m ago` : `updated ${Math.floor(minutes / 60)}h ago`
  }, [at, now, refreshing])

  if (!label) return null
  return <span className="sv-stats__updated">{label}</span>
}

export function CheckTab({ check, loading, onBack, origin = 'sessions' }) {
  return (
    <div className="space-y-3">
      <button
        type="button"
        onClick={onBack}
        className="text-xs px-2 py-1 -ml-2 rounded-lg transition-colors"
        style={{ color: 'var(--color-accent)' }}
      >
        ← Back to {origin}
      </button>

      {loading && (
        <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
          Loading check…
        </p>
      )}

      {!loading && check && (
        <>
          <div>
            <h2 className="text-sm font-semibold" style={{ color: 'var(--color-text-primary)' }}>
              {check.paper_title || check.paper_source}
            </h2>
            <p className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
              {formatTime(check.timestamp)} · {check.status} ·{' '}
              {check.llm_model || 'no model recorded'} ·{' '}
              {check.extraction_method || 'unknown extraction'}
            </p>
          </div>

          <div className="sv-stats__tiles sv-stats__tiles--check">
            <Tile label="References" value={num(check.total_refs)} />
            <Tile label="Verified" value={num(check.refs_verified)} />
            <Tile label="Errors" value={num(check.errors_count)} />
          </div>

          <div className="space-y-1">
            {(check.references || []).map((ref, i) => {
              const status = getEffectiveReferenceStatus(ref, true)
              const meta = STATUS_ICONS[status] || STATUS_ICONS.unverified
              return (
                <div
                  key={i}
                  className="flex items-start gap-2 px-2 py-1.5 rounded-lg text-xs"
                  style={{
                    backgroundColor: 'var(--color-bg-primary)',
                    border: '1px solid var(--color-border)',
                  }}
                >
                  <span className={'sv-square sv-stats__ref-status sv-square--' + meta.square} role="img" title={meta.label} aria-label={meta.label} />
                  <span className="flex-1 min-w-0" style={{ color: 'var(--color-text-primary)' }}>
                    <span className="block truncate">{ref.title || '(untitled reference)'}</span>
                    {ref.authors && (
                      <span
                        className="block truncate"
                        style={{ color: 'var(--color-text-secondary)' }}
                      >
                        {Array.isArray(ref.authors) ? ref.authors.join(', ') : ref.authors}
                        {ref.year ? ` (${ref.year})` : ''}
                      </span>
                    )}
                  </span>
                </div>
              )
            })}
            {(check.references || []).length === 0 && (
              <p className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>
                No per-reference detail was stored for this check.
              </p>
            )}
          </div>
        </>
      )}
    </div>
  )
}
