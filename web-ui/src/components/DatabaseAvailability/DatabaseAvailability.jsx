import { useEffect, useId, useRef, useState } from 'react'
import Button from '../common/Button'
import { useDatabaseHealth } from '../../hooks/useDatabaseHealth'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useCheckStore } from '../../stores/useCheckStore'
import { useSettingsStore } from '../../stores/useSettingsStore'
import {
  availabilityTone, DATABASE_HEALTH_STALE_MS, healthAgeLabel, healthProviders, providerStatus, summarizeHealth,
} from '../../utils/databaseHealth'
import './DatabaseAvailability.css'

function ProviderStatus({ provider }) {
  const status = providerStatus(provider)
  return (
    <span className={`database-availability-status database-availability-${status.tone}`}>
      <span aria-hidden="true">{status.symbol}</span><span>{status.label}</span>
    </span>
  )
}

function ProviderRow({ provider, now }) {
  const status = providerStatus(provider)
  const checkedAt = provider.checked_at ? Date.parse(provider.checked_at) : null
  const retryRemaining = provider.retry_after_seconds > 0
    ? Math.max(0, Math.ceil(provider.retry_after_seconds - (checkedAt ? (now - checkedAt) / 1000 : 0))) : null
  const probeTitle = provider.probe?.title || provider.probe_title || provider.test_reference?.title
  const freshness = typeof provider.freshness === 'string' ? provider.freshness : provider.freshness?.status
  return (
    <li className="database-availability-provider">
      <details>
        <summary>
          <span className="database-availability-provider-name">
            {provider.label || provider.provider}
            {provider.kind === 'local' && <span className="database-availability-local">Local</span>}
          </span>
          <ProviderStatus provider={provider} />
        </summary>
        <div className="database-availability-provider-detail">
          <p>{provider.detail || (status.tone === 'success' ? provider.kind === 'local' ? 'A read-only database query succeeded.' : 'The expected test reference was found.' : status.label)}</p>
          {probeTitle && <p>Test reference: {probeTitle}</p>}
          {provider.probe?.identifier && <p>Test identifier: {provider.probe.identifier}</p>}
          {retryRemaining != null && retryRemaining > 0 && <p>Retry available in {retryRemaining} seconds.</p>}
          {Number.isFinite(provider.duration_ms) && <p>Response time: {provider.duration_ms >= 1000 ? `${(provider.duration_ms / 1000).toFixed(1)} s` : `${provider.duration_ms} ms`}</p>}
          {freshness && <p>Snapshot freshness: {freshness}</p>}
          {provider.snapshot_release && <p>Snapshot release: {provider.snapshot_release}</p>}
          {Number.isFinite(provider.snapshot_age_days) && <p>Snapshot age: {provider.snapshot_age_days} days</p>}
          {provider.status === 'credentials' && (
            <Button type="button" variant="outline" size="pill" onClick={() => useSettingsStore.getState().openSettings('API Keys')}>Open API Keys</Button>
          )}
        </div>
      </details>
    </li>
  )
}

function AvailabilityContent({ health, compact = false, closeButton = null }) {
  const [expanded, setExpanded] = useState(false)
  const { active, available, issues, inactive } = summarizeHealth(health.providers)
  const stale = health.checkedAt && health.now - health.checkedAt > DATABASE_HEALTH_STALE_MS
  const titleId = useId()
  const listId = useId()
  const summary = health.loading ? 'Checking databases…' : health.error ? 'Availability refresh failed'
    : stale ? 'Availability observation expired'
      : active.length ? `${available} of ${active.length} available` : 'Availability unchecked'
  const summaryTone = health.loading || stale || !active.length ? 'muted'
    : health.error ? 'warning' : availabilityTone(available, active.length)
  const rows = compact || expanded ? [...issues, ...active.filter(row => !issues.includes(row))] : issues

  return (
    <section className={`database-availability-content ${compact ? 'database-availability-compact' : ''}`} aria-labelledby={titleId}>
      <div className="database-availability-heading">
        <h3 id={titleId}>Database availability</h3>
        {closeButton}
        <span className={`database-availability-summary database-availability-${summaryTone}`} role="status">{summary}</span>
      </div>
      {health.error ? (
        <p className="database-availability-description" role="status">{health.error}</p>
      ) : health.loading && !health.providers.length ? (
        <p className="database-availability-description">Looking up a known reference in each configured database.</p>
      ) : stale ? (
        <p className="database-availability-description">Check again for a current observation. The previous results appear below.</p>
      ) : issues.length ? (
        <p className="database-availability-description">Verification can continue. Some references may remain unverified while these sources need attention.</p>
      ) : active.length ? (
        <p className="database-availability-description">The configured database checks succeeded.</p>
      ) : (
        <p className="database-availability-description">Availability checks use real references and the configured database connections.</p>
      )}
      {!!rows.length && (
        <ul className="database-availability-list" id={listId}>
          {rows.map(provider => <ProviderRow key={provider.provider} provider={provider} now={health.now} />)}
        </ul>
      )}
      <div className="database-availability-actions">
        {!compact && active.length > issues.length && (
          <button type="button" className="database-availability-text-button" onClick={() => setExpanded(value => !value)} aria-expanded={expanded} aria-controls={listId}>
            {expanded ? 'Show issues only' : 'Show all databases'} <span aria-hidden="true">{expanded ? '⌃' : '⌄'}</span>
          </button>
        )}
        <Button type="button" variant="outline" size="pill" loading={health.loading} disabled={health.loading} onClick={() => health.refresh({ force: true })}>Check again</Button>
      </div>
      {!!inactive.length && (
        <details className="database-availability-inactive">
          <summary>{inactive.length} optional source{inactive.length === 1 ? '' : 's'} disabled or unconfigured</summary>
          <ul className="database-availability-list">{inactive.map(provider => <ProviderRow key={provider.provider} provider={provider} now={health.now} />)}</ul>
        </details>
      )}
      <p className="database-availability-time">{health.loading ? 'Checking now…' : healthAgeLabel(health.checkedAt, health.now)}</p>
    </section>
  )
}

export function DatabaseAvailabilityPanel() {
  const health = useDatabaseHealth()
  return <div className="database-availability-panel"><AvailabilityContent health={health} /></div>
}

export function DatabaseAvailabilityIndicator() {
  const health = useDatabaseHealth()
  const [open, setOpen] = useState(false)
  const containerRef = useRef(null)
  const triggerRef = useRef(null)
  const closeRef = useRef(null)
  const popupId = useId()
  const { active, available, issues } = summarizeHealth(health.providers)
  const stale = health.checkedAt && health.now - health.checkedAt > DATABASE_HEALTH_STALE_MS
  const label = health.loading ? 'Checking…' : health.error ? 'Check failed' : stale ? 'Stale'
    : issues.length ? `${issues.length} issue${issues.length === 1 ? '' : 's'}` : active.length ? 'Available' : 'Unchecked'
  const tone = health.loading || stale || !active.length ? 'muted' : health.error ? 'warning' : availabilityTone(available, active.length)

  useEffect(() => {
    if (!open) return
    closeRef.current?.focus()
    const pointerDown = event => {
      if (!containerRef.current?.contains(event.target)) setOpen(false)
    }
    const keyDown = event => {
      if (event.key === 'Escape') {
        event.preventDefault()
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener('pointerdown', pointerDown)
    document.addEventListener('keydown', keyDown)
    return () => {
      document.removeEventListener('pointerdown', pointerDown)
      document.removeEventListener('keydown', keyDown)
    }
  }, [open])

  return (
    <div className="database-availability-indicator" ref={containerRef}>
      <button ref={triggerRef} type="button" className={`database-availability-trigger database-availability-${tone}`} aria-label={`Database availability: ${label}`} aria-expanded={open} aria-controls={popupId} aria-haspopup="dialog" onClick={() => setOpen(value => !value)}>
        <span className="database-availability-dot" aria-hidden="true" /><span className="database-availability-trigger-label">Databases · </span><span>{label}</span><span aria-hidden="true">⌄</span>
      </button>
      {open && (
        <div className="database-availability-popover" id={popupId} role="dialog" aria-label="Database availability">
          <AvailabilityContent health={health} compact closeButton={<button type="button" ref={closeRef} className="database-availability-close" aria-label="Close database availability" onClick={() => { setOpen(false); triggerRef.current?.focus() }}>×</button>} />
        </div>
      )}
    </div>
  )
}

export function DatabaseAvailabilityHeader() {
  const selectedCheckId = useHistoryStore(state => state.selectedCheckId)
  const selectedCheck = useHistoryStore(state => state.selectedCheck)
  const currentCheckId = useCheckStore(state => state.currentCheckId)
  const viewingDocument = Number.isInteger(selectedCheckId) && selectedCheckId > 0
    && (selectedCheck?.id === selectedCheckId || currentCheckId === selectedCheckId)
  return viewingDocument ? <DatabaseAvailabilityIndicator /> : null
}

export function DatabaseCoverageNotice({ snapshot }) {
  const providers = healthProviders(snapshot)
  const { issues } = summarizeHealth(providers)
  if (!issues.length) return null
  return (
    <details className="database-availability-run-notice">
      <summary>Database availability needed attention during this check</summary>
      <p>This observation belongs to the saved run. Some references may have reduced database coverage.</p>
      <ul>{issues.map(provider => <li key={provider.provider}>{provider.label || provider.provider}: {providerStatus(provider).label}{provider.detail ? ` — ${provider.detail}` : ''}</li>)}</ul>
    </details>
  )
}
