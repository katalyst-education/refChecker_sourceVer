import { useCallback, useEffect, useState } from 'react'
import { useConfigStore } from '../../stores/useConfigStore'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useAuthStore } from '../../stores/useAuthStore'
import { useKeyStore } from '../../stores/useKeyStore'
import { openExternal, isTauri } from '../../utils/tauriBridge'
import * as api from '../../utils/api'

/**
 * First-launch guidance for the app.
 *
 * Shown above the input section when:
 *  - the user hasn't dismissed it in this browser, AND
 *  - they're missing an LLM config, or in single-user/local mode have no
 *    local database directory configured.
 *
 * Dismissed state persists per-browser via localStorage.
 */
const DISMISS_KEY = 'refchecker.onboarding.dismissed.v1'
const API_KEYS_CHANGED_EVENT = 'refchecker:api-keys-updated'

export default function OnboardingBanner({ onOpenSettings }) {
  const configs = useConfigStore(s => s.configs)
  const settings = useSettingsStore(s => s.settings)
  const multiuser = useAuthStore(s => s.multiuser)
  const browserKeys = useKeyStore(s => s.keys)
  const hasLocalKey = useKeyStore(s => s.hasKey)
  const [semanticScholarHasKey, setSemanticScholarHasKey] = useState(false)
  const [paperclipHasKey, setPaperclipHasKey] = useState(false)
  const [dismissed, setDismissed] = useState(() => {
    try { return localStorage.getItem(DISMISS_KEY) === '1' } catch { return false }
  })

  // Refetch settings the first time we render so the offline-DB hint
  // doesn't show during the initial paint when settings are still null.
  const fetchSettings = useSettingsStore(s => s.fetchSettings)
  useEffect(() => { fetchSettings?.() }, [fetchSettings])

  const refreshBonusKeyStatuses = useCallback(() => {
    let cancelled = false
    api.getSemanticScholarKeyStatus()
      .then(res => { if (!cancelled) setSemanticScholarHasKey(!!res.data?.has_key) })
      .catch(() => { if (!cancelled) setSemanticScholarHasKey(false) })
    api.getPaperclipKeyStatus()
      .then(res => { if (!cancelled) setPaperclipHasKey(!!res.data?.has_key) })
      .catch(() => { if (!cancelled) setPaperclipHasKey(false) })
    return () => { cancelled = true }
  }, [])

  useEffect(() => {
    const cancelRefresh = refreshBonusKeyStatuses()
    const handleApiKeysChanged = () => { refreshBonusKeyStatuses() }
    window.addEventListener(API_KEYS_CHANGED_EVENT, handleApiKeysChanged)
    return () => {
      cancelRefresh?.()
      window.removeEventListener(API_KEYS_CHANGED_EVENT, handleApiKeysChanged)
    }
  }, [refreshBonusKeyStatuses])

  if (dismissed) return null

  const hasLlm = Array.isArray(configs) && configs.some(c => c.has_key || c.id)
  const dbPathSet = !!settings?.db_path?.value
  const hasBrowserKey = (key) => Boolean(browserKeys?.[key]) || Boolean(hasLocalKey?.(key))
  const hasSemanticScholarKey = hasBrowserKey('semantic_scholar') || semanticScholarHasKey
  const hasPaperclipKey = hasBrowserKey('paperclip') || paperclipHasKey
  // Previously auto-hid the banner when LLM and DB were both
  // configured, but that also hid the OPTIONAL bonus steps (Semantic
  // Scholar key, Paperclip key) before the user ever saw them. Users
  // reported "the guide on first page isn't shown" once their
  // primary setup was done. Keep the banner visible until the user
  // explicitly clicks Dismiss; the steps themselves render a green
  // "configured" tag next to their checklist items so the banner
  // doesn't nag for things already done.
  // const allDone = hasLlm && (multiuser || dbPathSet)
  // if (allDone) return null
  void hasLlm; void dbPathSet

  const dismiss = () => {
    try { localStorage.setItem(DISMISS_KEY, '1') } catch { /* storage may be blocked (private mode); dismissal is best-effort */ }
    setDismissed(true)
  }

  const link = (label, onClick) => <button type="button" onClick={onClick} className="no-hover-fx sv-link">{label}</button>

  return (
    <section className="sv-onboarding" aria-labelledby="sv-onboarding-title">
      <div className="sv-onboarding__main">
        <h2 id="sv-onboarding-title" className="sv-onboarding__title">Welcome to SourceVerifier</h2>
        <p className="sv-onboarding__intro">
          {multiuser
            ? 'Adding an LLM API key will make bibliography parsing more accurate. You can upload a paper right now and it will still work using public APIs.'
            : 'Two quick things will make it noticeably faster and more accurate. Both are optional — you can upload a paper right now and it will work out of the box using public APIs.'}
        </p>

        <ol className="sv-onboarding__steps">
          <Step done={hasLlm} marker="1" title="Add an LLM API key">
            Used for accurate bibliography parsing.
            {multiuser
              ? ' OpenAI, Anthropic, Google, or Azure are supported.'
              : ' OpenAI, Anthropic, Google, Azure, a local vLLM server, or LM Studio are supported.'}
            {' '}Open {link('Settings → LLM', () => onOpenSettings?.('LLM'))}{' '}
            to paste your key — click <b>Test connection</b> first, then Save.
          </Step>

          {!multiuser && (
            <Step done={dbPathSet} marker="2" title="(Optional) Download the offline database pack" doneLabel="— directory configured">
              Speeds up verification and supports checks without an internet round-trip.
              Open {link('Settings → General', () => onOpenSettings?.('General'))},
              click <b>Use default</b> next to <i>Local Database Directory</i>, then{' '}
              <b>Build local databases</b> below it.
            </Step>
          )}

          <Step done={hasSemanticScholarKey} marker="i" optional title="Bonus: Semantic Scholar API key">
            Reduces verification delays. Get a free key at{' '}
            {link('semanticscholar.org/product/api', () => openExternal('https://www.semanticscholar.org/product/api'))}
            {' '}and add it under {link('Settings → API Keys', () => onOpenSettings?.('API Keys'))}.
          </Step>

          <Step done={hasPaperclipKey} marker="i" optional title="Bonus: Paperclip key (biomedical / arXiv full-text)">
            Adds full-text sources for medical and life-sciences references. Get a key at{' '}
            {link('paperclip.gxl.ai/keys', () => openExternal('https://paperclip.gxl.ai/keys'))}
            {' '}and add it under {link('Settings → API Keys', () => onOpenSettings?.('API Keys'))}.
          </Step>
        </ol>
        {isTauri() && (
          <p className="sv-onboarding__tip">
            Tip: keys live in the encrypted local DB, never on a server. Updates are checked on every launch (Settings → App updates).
          </p>
        )}
      </div>

      <button type="button" onClick={dismiss} className="no-hover-fx sv-button sv-button--ghost sv-onboarding__dismiss"
        title="Hide this banner (re-show by clearing site data)">
        Dismiss
      </button>
    </section>
  )
}

function Step({ done, marker, optional = false, title, doneLabel = '— configured', children }) {
  return (
    <li className="sv-onboarding__step">
      <span className={'sv-onboarding__marker' + (done ? ' sv-onboarding__marker--done' : optional ? ' sv-onboarding__marker--optional' : '')} aria-hidden="true">
        {done ? '✓' : marker}
      </span>
      <div className="sv-onboarding__text">
        <div className="sv-onboarding__step-title">
          {title} {done && <span className="sv-onboarding__done">{doneLabel}</span>}
        </div>
        <div className="sv-onboarding__step-detail">{children}</div>
      </div>
    </li>
  )
}
