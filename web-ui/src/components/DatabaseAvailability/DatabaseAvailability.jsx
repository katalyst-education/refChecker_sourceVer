import { useEffect, useId, useRef, useState } from 'react'
import { useDatabaseHealth } from '../../hooks/useDatabaseHealth'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { CheckmarkIcon, ChevronDownIcon } from '../Shell/ShellIcons'
import { CloseIcon, RenewIcon, WarningAltIcon } from '../Start/StartIcons'
import {
  availabilityTone, DATABASE_HEALTH_STALE_MS, healthAgeLabel, healthProviders, providerStatus, sourceCountText, summarizeHealth,
} from '../../utils/databaseHealth'
import './DatabaseAvailability.css'
import './DatabaseDrawer.scss'

function retryRemaining(provider, now) {
  if (!(provider.retry_after_seconds > 0)) return null
  const checkedAt = provider.checked_at ? Date.parse(provider.checked_at) : null
  return Math.max(0, Math.ceil(provider.retry_after_seconds - (checkedAt ? (now - checkedAt) / 1000 : 0)))
}

function ProblemRow({ provider, now }) {
  const status = providerStatus(provider)
  const retry = retryRemaining(provider, now)
  return (
    <li className="sv-db__row sv-db__row--problem">
      <WarningAltIcon size={16} className="sv-db__warning-icon" />
      <div className="sv-db__name-block">
        <span className="sv-db__name">{provider.label || provider.provider}{provider.kind === 'local' && <span className="sv-db__pill">Local</span>}</span>
        <span className="sv-db__reason">
          {provider.detail || status.label}
          {retry > 0 && <> Retry available in {retry} seconds.</>}
          {provider.status === 'credentials' && <>{' '}<button type="button" className="no-hover-fx sv-link" onClick={() => useSettingsStore.getState().openSettings('API Keys')}>Open API Keys</button></>}
        </span>
      </div>
      <span className="sv-db__problem-status">{status.label}</span>
    </li>
  )
}

function ProviderRow({ provider }) {
  const status = providerStatus(provider)
  return (
    <li className="sv-db__row">
      <span className="sv-db__name">{provider.label || provider.provider}{provider.kind === 'local' && <span className="sv-db__pill">Local</span>}</span>
      <span className="sv-db__spacer" />
      <span className={'sv-db__status sv-db__status--' + status.tone}>
        {status.tone === 'success' && <CheckmarkIcon size={14} />}{status.label}
      </span>
    </li>
  )
}

/** Summary line, tone and intro text shared by the trigger and the drawer. */
function describeHealth(health) {
  const { active, available, issues, inactive } = summarizeHealth(health.providers)
  const stale = !!health.checkedAt && health.now - health.checkedAt > DATABASE_HEALTH_STALE_MS
  const summary = health.loading ? 'Checking databases…' : health.error ? 'Availability refresh failed'
    : stale ? 'Availability observation expired'
      : active.length ? sourceCountText(available, active.length, 'available') : 'Availability unchecked'
  const tone = health.loading || stale || !active.length ? 'muted' : health.error ? 'warning' : availabilityTone(available, active.length)
  const intro = health.error ? health.error
    : health.loading && !health.providers.length ? 'Looking up a known reference in each configured database.'
      : stale ? 'Check again for a current observation. The previous results appear below.'
        : issues.length ? 'Verification can continue. Some references may remain unverified while these sources need attention.'
          : active.length ? 'The configured database checks succeeded.'
            : 'Availability checks use real references and the configured database connections.'
  const trigger = health.loading ? 'Checking…' : health.error ? 'Check failed' : stale ? 'Stale'
    : issues.length ? issues.length + (issues.length === 1 ? ' issue' : ' issues') : active.length ? 'Available' : 'Unchecked'
  // Only this state puts an "n of m available" count into the summary.
  const counted = !health.loading && !health.error && !stale && active.length > 0
  return { active, issues, inactive, stale, counted, summary, tone, intro, trigger }
}

function DatabaseDrawer({ health, info, onClose, closeRef, titleId }) {
  const drawer = useRef(null)
  const rows = info.active.filter(provider => !info.issues.includes(provider))
  const onKeyDown = (event) => {
    if (event.key !== 'Tab') return
    const focusable = [...drawer.current.querySelectorAll('button:not([disabled]), summary, [href]')]
    if (!focusable.length) return
    const first = focusable[0]
    const last = focusable[focusable.length - 1]
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
  }
  return (
    <>
      <div className="sv-db__scrim" aria-hidden="true" onClick={onClose} />
      <aside ref={drawer} className="sv-db__drawer" role="dialog" aria-modal="true" aria-labelledby={titleId} onKeyDown={onKeyDown}>
        <div className="sv-db__header">
          <div>
            <h2 id={titleId} className="sv-db__title">Database availability</h2>
            <p className={'sv-db__summary sv-db__summary--' + info.tone} role="status">{info.summary}</p>
          </div>
          <button ref={closeRef} type="button" className="no-hover-fx sv-db__close" aria-label="Close database availability" onClick={onClose}>
            <CloseIcon size={20} />
          </button>
        </div>
        <p className="sv-db__intro">{info.intro}</p>
        {info.counted && <p className="sv-db__intro">Availability counts configured sources that passed availability probes, not the sources used to check your references. Actual lookups vary by reference.</p>}
        <div className="sv-db__body">
          {(info.issues.length > 0 || rows.length > 0) && (
            <ul className="sv-db__list" aria-label="Databases">
              {info.issues.map(provider => <ProblemRow key={provider.provider} provider={provider} now={health.now} />)}
              {rows.map(provider => <ProviderRow key={provider.provider} provider={provider} />)}
            </ul>
          )}
          {info.inactive.length > 0 && (
            <details className="sv-db__inactive">
              <summary className="no-hover-fx">{info.inactive.length} optional source{info.inactive.length === 1 ? '' : 's'} disabled or unconfigured</summary>
              <ul className="sv-db__list">{info.inactive.map(provider => <ProviderRow key={provider.provider} provider={provider} />)}</ul>
            </details>
          )}
        </div>
        <div className="sv-db__footer">
          <span className="sv-db__time">{health.loading ? 'Checking now…' : healthAgeLabel(health.checkedAt, health.now)}</span>
          <button type="button" className="no-hover-fx sv-button sv-button--tertiary sv-db__again" aria-disabled={health.loading || undefined}
            aria-busy={health.loading || undefined} onClick={() => { if (!health.loading) health.refresh({ force: true }) }}>
            Check again<RenewIcon size={16} />
          </button>
        </div>
      </aside>
    </>
  )
}

/**
 * Header trigger "Databases · n issues" (Figma 47:2047) with the right-hand
 * availability drawer. Fed by the shared database-health store; "Check
 * again" forces a fresh probe.
 */
export function DatabaseAvailabilityHeader() {
  const health = useDatabaseHealth()
  const [open, setOpen] = useState(false)
  const triggerRef = useRef(null)
  const closeRef = useRef(null)
  const titleId = useId()
  const info = describeHealth(health)
  const dot = info.issues.length || health.error ? 'warning' : info.active.length && !info.stale ? 'success' : 'muted'

  useEffect(() => {
    if (!open) return undefined
    closeRef.current?.focus()
    // Escape closes the drawer wherever focus is (e.g. after a re-render).
    const onKey = (event) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      setOpen(false)
      triggerRef.current?.focus()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open])
  const close = () => { setOpen(false); triggerRef.current?.focus() }

  return (
    <div className="sv-db">
      <button ref={triggerRef} type="button" className="no-hover-fx sv-db__trigger"
        aria-expanded={open} aria-haspopup="dialog" onClick={() => setOpen(value => !value)}>
        <span className={'sv-db__dot sv-db__dot--' + dot} aria-hidden="true" />
        <span className="sv-db__trigger-label"><span className="sv-db__trigger-prefix">Databases ·</span>{' '}{info.trigger}</span>
        <ChevronDownIcon size={14} />
      </button>
      {open && <DatabaseDrawer health={health} info={info} onClose={close} closeRef={closeRef} titleId={titleId} />}
    </div>
  )
}

export function DatabaseCoverageNotice({ snapshot }) {
  const providers = healthProviders(snapshot)
  const { issues } = summarizeHealth(providers)
  if (!issues.length) return null
  return (
    <details className="database-availability-run-notice">
      <summary>Database availability needed attention during this check</summary>
      <p>This availability observation belongs to the saved run. It is not a record of the lookups made for this check. Some references may have reduced database coverage.</p>
      <ul>{issues.map(provider => <li key={provider.provider}>{provider.label || provider.provider}: {providerStatus(provider).label}{provider.detail ? ` — ${provider.detail}` : ''}</li>)}</ul>
    </details>
  )
}
