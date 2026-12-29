import { useEffect, useRef, useState } from 'react'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useKeyStore } from '../../stores/useKeyStore'
import { useAuthStore } from '../../stores/useAuthStore'
import LLMSelector from '../Sidebar/LLMSelector'
import * as api from '../../utils/api'
import { logger } from '../../utils/logger'
import { appPageFromPath } from '../../utils/checkRoute'
import { invokeTauri, isTauri, openExternal, getAppVersion } from '../../utils/tauriBridge'
import { collectDiagnostics, diagnosticsToText } from '../../utils/diagnostics'
import EnableAccountsForm from './EnableAccountsForm'
import SettingsRow from './SettingsRow'
import StartDialog from '../Start/StartDialog'
import { ChevronDownIcon, DownloadIcon } from '../Shell/ShellIcons'
import { CloseIcon } from '../Start/StartIcons'
import '../Start/StartPage.scss'
import '../Pages/Pages.scss'
import './Settings.scss'

const REPO_URL = 'https://github.com/ArioMoniri/refchecker'
// Bug reports / feature requests go upstream to Mark Russinovich's repo;
// release downloads stay on this fork (where the desktop builds are published).
const ISSUES_URL = 'https://github.com/markrussinovich/refchecker'

function formatApiError(detail, fallback) {
  if (typeof detail === 'string' && detail) return detail
  if (Array.isArray(detail)) {
    const messages = detail.map((item) => item?.msg || item?.message).filter(Boolean)
    if (messages.length) return messages.join('; ')
  }
  return fallback
}

/**
 * Settings page (Figma 153:10011): side navigation and one box of rows per
 * section. Only "General" is drawn; the other sections keep their content
 * inside the same frame. Opened and closed through useSettingsStore, so
 * every existing deep link (openSettings(section)) still works.
 */
export default function SettingsPanel({ mainId, theme, onThemeChange }) {
  const {
    settings,
    isLoading,
    version,
    isSettingsOpen,
    closeSettings,
    updateSetting,
    fetchSettings,
    initialSection,
  } = useSettingsStore()
  const headingRef = useRef(null)
  const [activeSection, setActiveSection] = useState('General')
  const [cacheClearLoading, setCacheClearLoading] = useState(false)
  const [cacheClearSuccess, setCacheClearSuccess] = useState(false)
  const [cacheClearError, setCacheClearError] = useState(null)
  const [cacheClearConfirm, setCacheClearConfirm] = useState(false)
  const [authenticatedBrowser, setAuthenticatedBrowser] = useState(null)
  const [authenticatedBrowserBusy, setAuthenticatedBrowserBusy] = useState(false)

  // Honor deep-links from the onboarding banner (and anywhere else that
  // calls openSettings(section)) by jumping to the requested pane.
  useEffect(() => {
    if (isSettingsOpen && initialSection) {
      setActiveSection(initialSection)
    }
  }, [isSettingsOpen, initialSection])

  // Key store for Semantic Scholar API key management
  const { hasKey, setKey, deleteKey } = useKeyStore()
  const multiuser = useAuthStore(state => state.multiuser)

  useEffect(() => {
    if (!isSettingsOpen || activeSection !== 'General' || multiuser) return
    let cancelled = false
    api.getAuthenticatedSourceSession()
      .then(response => { if (!cancelled) setAuthenticatedBrowser(response.data) })
      .catch(() => { if (!cancelled) setAuthenticatedBrowser(null) })
    return () => { cancelled = true }
  }, [isSettingsOpen, activeSection, multiuser])

  const closeAuthenticatedBrowser = async () => {
    setAuthenticatedBrowserBusy(true)
    try {
      await api.closeAuthenticatedSourceSession()
      setAuthenticatedBrowser({ active: false, domain: null })
    } finally {
      setAuthenticatedBrowserBusy(false)
    }
  }
  // Accounts / Teams section needs the full auth picture (single vs multi-user,
  // configured OAuth providers, and the signed-in user when there is one).
  const authRequired = useAuthStore(state => state.authRequired)
  const authProviders = useAuthStore(state => state.providers)
  const authUser = useAuthStore(state => state.user)
  const loginWithGoogle = useAuthStore(state => state.loginWithGoogle)
  const loginWithGithub = useAuthStore(state => state.loginWithGithub)
  const loginWithMicrosoft = useAuthStore(state => state.loginWithMicrosoft)
  const authLogout = useAuthStore(state => state.logout)

  // Semantic Scholar API key state
  const [ssIsEditing, setSsIsEditing] = useState(false)
  const [ssApiKey, setSsApiKey] = useState('')
  // Paperclip — same lifecycle as the SS key (Set / Edit / Remove).
  // Multi-user keeps it browser-only; single-user stores it locally so
  // the secondary tier auto-activates after restarts.
  const [pcApiKey, setPcApiKey] = useState('')
  const [pcIsEditing, setPcIsEditing] = useState(false)
  const [pcIsSaving, setPcIsSaving] = useState(false)
  const [pcError, setPcError] = useState(null)
  const [pcServerHasKey, setPcServerHasKey] = useState(false)
  const [pcKeyStorage, setPcKeyStorage] = useState(null)
  const [ssIsSaving, setSsIsSaving] = useState(false)
  const [ssIsValidating, setSsIsValidating] = useState(false)
  const [ssError, setSsError] = useState(null)
  const [ssServerHasKey, setSsServerHasKey] = useState(false)
  const [ssKeyStorage, setSsKeyStorage] = useState(null)
  const [gbApiKey, setGbApiKey] = useState('')
  const [gbIsEditing, setGbIsEditing] = useState(false)
  const [gbIsSaving, setGbIsSaving] = useState(false)
  const [gbIsValidating, setGbIsValidating] = useState(false)
  const [gbError, setGbError] = useState(null)
  const [gbServerHasKey, setGbServerHasKey] = useState(false)
  const [gbKeyStorage, setGbKeyStorage] = useState(null)
  const [snApiKey, setSnApiKey] = useState('')
  const [snIsEditing, setSnIsEditing] = useState(false)
  const [snIsSaving, setSnIsSaving] = useState(false)
  const [snIsValidating, setSnIsValidating] = useState(false)
  const [snError, setSnError] = useState(null)
  const [snServerHasKey, setSnServerHasKey] = useState(false)
  const [snKeyStorage, setSnKeyStorage] = useState(null)
  const [contactEmail, setContactEmail] = useState('')
  const [contactEmailDraft, setContactEmailDraft] = useState('')
  const [contactEmailEditing, setContactEmailEditing] = useState(false)
  const [contactEmailSaving, setContactEmailSaving] = useState(false)
  const [contactEmailError, setContactEmailError] = useState(null)
  const [contactEmailStorage, setContactEmailStorage] = useState(null)
  const ssHasKey = hasKey('semantic_scholar') || ssServerHasKey
  const gbHasKey = hasKey('google_books') || gbServerHasKey
  const snHasKey = snServerHasKey
  const pcHasKey = hasKey('paperclip') || pcServerHasKey
  // Server env keys ("environment" storage) serve all sessions, like env
  // LLM keys — users can override with a browser key but not remove them.
  const ssEnvKey = ssKeyStorage === 'environment'
  const gbEnvKey = gbKeyStorage === 'environment'
  const snEnvKey = snKeyStorage === 'environment'
  const pcEnvKey = pcKeyStorage === 'environment'
  // In single-user mode the server environment key wins over a key saved
  // here, so saving or removing one would have no effect: hide those actions.
  const ssEnvLocked = !multiuser && ssEnvKey
  const gbEnvLocked = !multiuser && gbEnvKey
  const pcEnvLocked = !multiuser && pcEnvKey

  // Local DB path state
  const [dbPathLocal, setDbPathLocal] = useState(settings.db_path?.value || '')
  const [dbPathError, setDbPathError] = useState(null)
  const [dbPathSuccess, setDbPathSuccess] = useState(null)
  const [dbPathSaving, setDbPathSaving] = useState(false)

  // Cache directory state
  const [cacheDirLocal, setCacheDirLocal] = useState(settings.cache_dir?.value || '')
  const [cacheDirError, setCacheDirError] = useState(null)
  const [cacheDirSuccess, setCacheDirSuccess] = useState(null)
  const [cacheDirSaving, setCacheDirSaving] = useState(false)

  // Dynamic Tauri bundle version. Falls back to the backend's CLI
  // version when running outside the desktop wrapper.
  const [appVersion, setAppVersion] = useState(null)
  useEffect(() => {
    let mounted = true
    if (isTauri()) {
      getAppVersion()
        .then((v) => { if (mounted) setAppVersion(v) })
        .catch(() => {})
    }
    return () => { mounted = false }
  }, [])

  // Tauri auto-updater UI state. The web-ui is also served outside the
  // desktop wrapper (Docker, plain pip install), so we avoid pulling
  // @tauri-apps/plugin-updater as a build-time dep and instead invoke
  // its commands at runtime via the global Tauri IPC bridge. The plugin
  // is registered Rust-side and covered by the `updater:default` and
  // `process:default` capability permissions.
  const [updateChecking, setUpdateChecking] = useState(false)
  const [updateStatus, setUpdateStatus] = useState(null) // { kind, text }
  const handleCheckForUpdates = async () => {
    setUpdateStatus(null)
    if (!isTauri()) {
      setUpdateStatus({ kind: 'info', text: 'Update checks only work inside the desktop app.' })
      return
    }
    setUpdateChecking(true)
    try {
      // plugin:updater|check returns:
      //   null  — no newer version OR signature/platform check failed
      //   { version, current_version, body, date, available?, ... }
      //
      // The plugin returns null silently when the running platform has
      // no matching `platforms.<target>` entry in the manifest (this
      // is how Intel Mac users on an Apple-Silicon-only release see
      // "You're on the latest"). Surface the raw response in the
      // status so the user can distinguish that case from a genuine
      // "up to date" answer.
      const update = await invokeTauri('plugin:updater|check')
      console.info('[updater] check response:', update)
      const noUpdate = !update || update.available === false ||
        (update.version && appVersion && update.version === appVersion)
      if (noUpdate) {
        const hint = appVersion
          ? `You're on ${appVersion}. If a newer version is published but this still says "latest," your Mac may be an Intel build and only arm64 builds ship — grab the right installer from the release page.`
          : "You're on the latest version."
        setUpdateStatus({ kind: 'ok', text: hint })
        return
      }
      setUpdateStatus({ kind: 'info', text: `Downloading ${update.version || 'update'}…` })
      // Tauri 2's `download_and_install` requires the `rid` (resource id)
      // returned by `check` and an `onEvent` Channel for progress events.
      // Pass both — null `onEvent` makes the plugin reject the call,
      // missing `rid` makes it reject with "missing required key rid".
      const { Channel } = await import('@tauri-apps/api/core')
      const channel = new Channel()
      await invokeTauri('plugin:updater|download_and_install', { rid: update.rid, onEvent: channel })
      setUpdateStatus({ kind: 'ok', text: `Update ${update.version || ''} installed — restarting…` })
      setTimeout(() => { invokeTauri('plugin:process|restart').catch(() => {}) }, 600)
    } catch (err) {
      const msg = (err && (err.message || err.toString && err.toString())) || 'Update check failed.'
      setUpdateStatus({ kind: 'error', text: msg })
    } finally {
      setUpdateChecking(false)
    }
  }
  const handleShowReleaseNotes = () => openExternal(`${REPO_URL}/releases/latest`)

  // Diagnostics state
  const [diagBuilding, setDiagBuilding] = useState(false)
  const [diagReport, setDiagReport] = useState(null)
  const [diagCopied, setDiagCopied] = useState(false)
  const handleBuildDiagnostics = async () => {
    setDiagBuilding(true)
    setDiagCopied(false)
    try {
      const report = await collectDiagnostics()
      setDiagReport(report)
    } catch (err) {
      setDiagReport({ error: err?.message || String(err) })
    } finally {
      setDiagBuilding(false)
    }
  }
  const handleCopyDiagnostics = async () => {
    if (!diagReport) return
    try {
      await navigator.clipboard.writeText(diagnosticsToText(diagReport))
      setDiagCopied(true)
      setTimeout(() => setDiagCopied(false), 1500)
    } catch { /* clipboard unavailable */ }
  }
  const [diagPreviewOpen, setDiagPreviewOpen] = useState(false)
  // "Download" and "Preview report" build the report on first use.
  const ensureDiagnostics = async () => {
    if (diagReport) return diagReport
    setDiagBuilding(true)
    setDiagCopied(false)
    try {
      const report = await collectDiagnostics()
      setDiagReport(report)
      return report
    } catch (err) {
      const failed = { error: err?.message || String(err) }
      setDiagReport(failed)
      return failed
    } finally {
      setDiagBuilding(false)
    }
  }
  const handlePreviewDiagnostics = async () => {
    if (diagPreviewOpen) { setDiagPreviewOpen(false); return }
    await ensureDiagnostics()
    setDiagPreviewOpen(true)
  }
  const handleDownloadDiagnostics = async () => {
    const report = await ensureDiagnostics()
    // A failed collection is shown in the preview instead of being downloaded.
    if (report.error) { setDiagPreviewOpen(true); return }
    const text = diagnosticsToText(report)
    const blob = new Blob([text], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `sourceverifier-diagnostics-${new Date().toISOString().replace(/[:.]/g, '-')}.json`
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }
  const handleOpenIssueWithDiagnostics = async () => {
    // GitHub rejects ?body= URLs above ~8 KB with a "Whoa there!
    // Your request URL is too long" page. Diagnostic JSON commonly
    // runs 4-20 KB, so we copy the body to the clipboard and open a
    // bare new-issue page. The placeholder body just tells the user
    // to paste — they'll have a single Cmd/Ctrl-V to drop the full
    // report into the issue.
    const body = diagReport
      ? '## What I expected\n\n\n## What happened\n\n\n## Diagnostic report\n\n```json\n' + diagnosticsToText(diagReport) + '\n```\n'
      : '## What I expected\n\n\n## What happened\n\n'
    try {
      await navigator.clipboard.writeText(body)
    } catch { /* clipboard may be unavailable in some contexts */ }
    const shortBody = diagReport
      ? '## What I expected\n\n\n## What happened\n\n\n<!-- Diagnostic report was copied to your clipboard. Paste it here (Cmd/Ctrl-V). -->\n'
      : '## What I expected\n\n\n## What happened\n\n'
    const url = `${ISSUES_URL}/issues/new?body=${encodeURIComponent(shortBody)}`
    openExternal(url)
  }

  // Local DB downloader state — drives the "Build local databases" inline
  // section under the db_path field. Selected DBs run via the existing
  // local_database_updater script through /api/databases/download.
  const [dbBuildOpen, setDbBuildOpen] = useState(false)
  const [dbBuildPick, setDbBuildPick] = useState({ s2: true, dblp: true, openalex: true })
  const [dbBuildMinYear, setDbBuildMinYear] = useState('2020')
  const [dbBuildStatus, setDbBuildStatus] = useState({}) // { s2: {status, log_tail, error}, ... }
  const [dbBuildStarting, setDbBuildStarting] = useState(false)
  const [dbBuildError, setDbBuildError] = useState(null)

  // Admin view of the local reference databases. In multi-user mode db_path is
  // hidden entirely, which left admins with no way to see whether the local S2
  // database exists or how far behind its snapshot had fallen.
  const [dbStatus, setDbStatus] = useState(null)
  const [dbStatusError, setDbStatusError] = useState(null)
  const showDbStatus = multiuser && authUser?.is_admin

  useEffect(() => {
    if (!isSettingsOpen || !showDbStatus) return
    let cancelled = false
    ;(async () => {
      try {
        const { data } = await api.getDatabaseStatus()
        if (!cancelled) { setDbStatus(data); setDbStatusError(null) }
      } catch (err) {
        if (!cancelled) setDbStatusError(err?.response?.data?.detail || err?.message || 'unavailable')
      }
    })()
    return () => { cancelled = true }
  }, [isSettingsOpen, showDbStatus])

  // Sync local db path when settings are fetched from the server
  useEffect(() => {
    if (settings.db_path?.value !== undefined) {
      setDbPathLocal(settings.db_path.value)
    }
  }, [settings.db_path?.value])

  // Sync cache dir when settings are fetched from the server
  useEffect(() => {
    if (settings.cache_dir?.value !== undefined) {
      setCacheDirLocal(settings.cache_dir.value)
    }
  }, [settings.cache_dir?.value])

  const handleDbPathSave = async () => {
    setDbPathError(null)
    setDbPathSuccess(null)
    setDbPathSaving(true)
    try {
      const response = await fetch('/api/settings/db_path', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value: dbPathLocal }),
      })
      const result = await response.json()
      if (!response.ok) {
        setDbPathError(result.detail || 'Failed to save')
      } else {
        setDbPathSuccess(result.message || 'Saved')
        fetchSettings()
      }
    } catch (err) {
      setDbPathError(err.message || 'Failed to save')
    } finally {
      setDbPathSaving(false)
    }
  }

  const handleClearCachedFiles = async () => {
    setCacheClearConfirm(false)
    setCacheClearLoading(true)
    setCacheClearSuccess(false)
    setCacheClearError(null)
    try {
      await api.clearCachedFiles()
      setCacheClearSuccess(true)
      setTimeout(() => setCacheClearSuccess(false), 4000)
    } catch (err) {
      setCacheClearError(err?.response?.data?.detail || err.message || 'Failed to clear cached files')
    } finally {
      setCacheClearLoading(false)
    }
  }

  // Poll download status while the panel is open AND any task is running.
  useEffect(() => {
    if (!dbBuildOpen) return
    let cancelled = false
    const poll = async () => {
      try {
        const res = await api.getDatabaseDownloadStatus()
        if (cancelled) return
        setDbBuildStatus(res.data.tasks || {})
      } catch {
        // settings panel can stay open in multiuser mode where caller isn't admin
      }
    }
    poll()
    const id = setInterval(poll, 3000)
    return () => { cancelled = true; clearInterval(id) }
  }, [dbBuildOpen])

  const handleDbBuildStart = async () => {
    setDbBuildError(null)
    const databases = Object.entries(dbBuildPick).filter(([, v]) => v).map(([k]) => k)
    if (!databases.length) {
      setDbBuildError('Pick at least one database to build.')
      return
    }
    setDbBuildStarting(true)
    try {
      const payload = { databases }
      const minYear = parseInt(dbBuildMinYear, 10)
      if (!Number.isNaN(minYear) && minYear >= 1900 && minYear <= 2100) {
        payload.openalex_min_year = minYear
      }
      if (dbPathLocal && dbPathLocal.trim()) {
        payload.directory = dbPathLocal.trim()
      }
      const res = await api.triggerDatabaseDownload(payload)
      if (res.data?.directory && !dbPathLocal) {
        setDbPathLocal(res.data.directory)
      }
      fetchSettings()
    } catch (err) {
      const detail = err.response?.data?.detail || err.message
      setDbBuildError(detail || 'Failed to start')
    } finally {
      setDbBuildStarting(false)
    }
  }

  const handleDbBuildCancel = async (dbName) => {
    try {
      await api.cancelDatabaseDownload(dbName)
    } catch {
      // ignore — UI will reflect the next poll
    }
  }

  // One-click "use default location" — backend resolves the canonical
  // path under the per-user data dir, creates it, and persists the
  // setting in a single round-trip.
  const handleAutoCreate = async (setting) => {
    try {
      const res = await api.autoCreatePath(setting)
      const path = res.data?.path
      if (!path) return
      if (setting === 'cache_dir') {
        setCacheDirLocal(path)
        setCacheDirError(null)
        setCacheDirSuccess('Default cache directory created.')
        updateSetting('cache_dir', path)
      } else if (setting === 'db_path') {
        setDbPathLocal(path)
        setDbPathError(null)
        setDbPathSuccess('Default database directory created.')
      }
      fetchSettings()
    } catch (err) {
      const msg = err.response?.data?.detail || err.message || 'Failed to auto-create'
      if (setting === 'cache_dir') setCacheDirError(msg)
      else setDbPathError(msg)
    }
  }

  const handleCacheDirSave = async () => {
    setCacheDirError(null)
    setCacheDirSuccess(null)
    setCacheDirSaving(true)
    try {
      const response = await fetch('/api/settings/cache_dir', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ value: cacheDirLocal }),
      })
      const result = await response.json()
      if (!response.ok) {
        setCacheDirError(result.detail || 'Failed to save')
      } else {
        setCacheDirSuccess(result.message || 'Saved')
        updateSetting('cache_dir', cacheDirLocal)
      }
    } catch (err) {
      setCacheDirError(err.message || 'Failed to save')
    } finally {
      setCacheDirSaving(false)
    }
  }

  // Load SS key status from server on mount. In multi-user mode the server
  // reports has_key when a shared environment key serves all sessions.
  const refreshSsKeyStatus = () => {
    api.getSemanticScholarKeyStatus().then(res => {
      setSsServerHasKey(res.data.has_key)
      setSsKeyStorage(res.data.storage || null)
    }).catch(() => {})
  }
  useEffect(refreshSsKeyStatus, [])

  const refreshGbKeyStatus = () => {
    api.getGoogleBooksKeyStatus().then(res => {
      setGbServerHasKey(res.data.has_key)
      setGbKeyStorage(res.data.storage || null)
    }).catch(() => {})
  }
  useEffect(refreshGbKeyStatus, [])

  const refreshSnKeyStatus = () => {
    api.getSpringerNatureKeyStatus().then(res => {
      setSnServerHasKey(res.data.has_key)
      setSnKeyStorage(res.data.storage || null)
    }).catch(() => {})
  }
  useEffect(refreshSnKeyStatus, [])

  // Same for Paperclip — server tells us whether a shared key is on file
  // (single-user database key, or a server environment key in multi-user
  // mode), while useKeyStore tracks the user's browser-cached key.
  const refreshPcKeyStatus = () => {
    api.getPaperclipKeyStatus().then(res => {
      setPcServerHasKey(res.data.has_key)
      setPcKeyStorage(res.data.storage || null)
    }).catch(() => {})
  }
  useEffect(refreshPcKeyStatus, [])


  const refreshContactEmail = () => {
    api.getContactEmail().then(res => {
      setContactEmail(res.data.contact_email || '')
      setContactEmailStorage(res.data.storage || null)
    }).catch(() => {})
  }
  useEffect(refreshContactEmail, [])

  // Close on escape key
  useEffect(() => {
    const handleEscape = (e) => {
      // Escape inside an open dialog closes that dialog, and inside a field it
      // belongs to the field (clear, close a list); neither closes the page.
      if (document.querySelector('dialog[open], .sv-settings [aria-modal="true"]') || e.target?.closest?.('input, textarea, select')) return
      // Only the visible page reacts: Help above Settings closes itself with
      // Escape, and Settings below Statistics or Help stays open.
      if (e.key === 'Escape' && isSettingsOpen && appPageFromPath(window.location.pathname) === 'settings') {
        closeSettings()
      }
    }
    document.addEventListener('keydown', handleEscape)
    return () => document.removeEventListener('keydown', handleEscape)
  }, [isSettingsOpen, closeSettings])

  // Settings is a page: move focus to its title when it opens.
  useEffect(() => {
    if (isSettingsOpen) headingRef.current?.focus()
  }, [isSettingsOpen])

  if (!isSettingsOpen) return null

  const notifyApiKeyStatusChanged = () => {
    try { window.dispatchEvent(new CustomEvent('refchecker:api-keys-updated')) } catch { /* event dispatch is advisory; ignore failures */ }
  }

  const handleSettingChange = (key, value) => {
    logger.info('SettingsPanel', `Updating setting ${key} to ${value}`)
    updateSetting(key, value)
  }

  // Semantic Scholar API key handlers: browser cache in multi-user, database in single-user.
  const handleSsSave = async () => {
    if (!ssApiKey.trim()) {
      setSsError('API key cannot be empty')
      return
    }
    try {
      setSsIsSaving(true)
      setSsIsValidating(true)
      setSsError(null)

      const validationResponse = await api.validateSemanticScholarKey(ssApiKey.trim())

      if (!validationResponse.data.valid) {
        setSsError(validationResponse.data.message || 'Invalid API key')
        setSsIsValidating(false)
        return
      }

      if (multiuser) {
        setKey('semantic_scholar', ssApiKey.trim())
        refreshSsKeyStatus()
        logger.info('SettingsPanel', 'SS API key saved to browser key cache')
      } else {
        await api.setSemanticScholarKey(ssApiKey.trim())
        deleteKey('semantic_scholar')
        setSsServerHasKey(true)
        logger.info('SettingsPanel', 'SS API key saved to local database')
      }
      notifyApiKeyStatusChanged()
      setSsIsValidating(false)
      setSsIsEditing(false)
      setSsApiKey('')
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to save SS key', err)
      setSsError(err.response?.data?.detail || 'Failed to save API key')
    } finally {
      setSsIsValidating(false)
      setSsIsSaving(false)
    }
  }

  const handleSsDelete = async () => {
    setSsIsSaving(true)
    try {
      if (multiuser) {
        deleteKey('semantic_scholar')
        refreshSsKeyStatus()
      } else {
        await api.deleteSemanticScholarKey()
        deleteKey('semantic_scholar')
        setSsServerHasKey(false)
      }
      setSsIsEditing(false)
      setSsApiKey('')
      setSsError(null)
      notifyApiKeyStatusChanged()
      logger.info('SettingsPanel', 'SS API key removed')
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to delete SS key', err)
    } finally {
      setSsIsSaving(false)
    }
  }

  const handleSsCancel = () => {
    setSsIsEditing(false)
    setSsApiKey('')
    setSsError(null)
  }

  const handleGbSave = async () => {
    if (!gbApiKey.trim()) {
      setGbError('API key cannot be empty')
      return
    }
    try {
      setGbIsSaving(true)
      setGbIsValidating(true)
      setGbError(null)
      const validationResponse = await api.validateGoogleBooksKey(gbApiKey.trim())
      if (!validationResponse.data.valid) {
        setGbError(validationResponse.data.message || 'Invalid API key')
        return
      }
      if (multiuser) {
        setKey('google_books', gbApiKey.trim())
        refreshGbKeyStatus()
      } else {
        await api.setGoogleBooksKey(gbApiKey.trim())
        deleteKey('google_books')
        setGbServerHasKey(true)
      }
      notifyApiKeyStatusChanged()
      setGbIsEditing(false)
      setGbApiKey('')
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to save Google Books key', err)
      setGbError(formatApiError(err.response?.data?.detail, 'Failed to save API key'))
    } finally {
      setGbIsValidating(false)
      setGbIsSaving(false)
    }
  }

  const handleGbDelete = async () => {
    setGbIsSaving(true)
    try {
      if (multiuser) {
        deleteKey('google_books')
        refreshGbKeyStatus()
      } else {
        await api.deleteGoogleBooksKey()
        deleteKey('google_books')
        setGbServerHasKey(false)
      }
      setGbIsEditing(false)
      setGbApiKey('')
      setGbError(null)
      notifyApiKeyStatusChanged()
    } catch (err) {
      setGbError(formatApiError(err.response?.data?.detail, 'Failed to remove API key'))
    } finally {
      setGbIsSaving(false)
    }
  }

  const handleGbCancel = () => {
    setGbIsEditing(false)
    setGbApiKey('')
    setGbError(null)
  }

  const handleSnSave = async () => {
    if (!snApiKey.trim()) {
      setSnError('API key cannot be empty')
      return
    }
    try {
      setSnIsSaving(true)
      setSnIsValidating(true)
      setSnError(null)
      const validationResponse = await api.validateSpringerNatureKey(snApiKey.trim())
      if (!validationResponse.data.valid) {
        setSnError(validationResponse.data.message || 'Invalid API key')
        return
      }
      await api.setSpringerNatureKey(snApiKey.trim())
      setSnServerHasKey(true)
      setSnKeyStorage('database')
      setSnIsEditing(false)
      setSnApiKey('')
      notifyApiKeyStatusChanged()
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to save Springer Nature key', err)
      setSnError(formatApiError(err.response?.data?.detail, 'Failed to save API key'))
    } finally {
      setSnIsValidating(false)
      setSnIsSaving(false)
    }
  }

  const handleSnDelete = async () => {
    try {
      setSnIsSaving(true)
      await api.deleteSpringerNatureKey()
      setSnServerHasKey(false)
      setSnIsEditing(false)
      setSnApiKey('')
      setSnError(null)
      notifyApiKeyStatusChanged()
    } catch (err) {
      setSnError(formatApiError(err.response?.data?.detail, 'Failed to remove API key'))
    } finally {
      setSnIsSaving(false)
    }
  }

  const handleSnCancel = () => {
    setSnIsEditing(false)
    setSnApiKey('')
    setSnError(null)
  }

  const handleContactEmailSave = async () => {
    try {
      setContactEmailSaving(true)
      setContactEmailError(null)
      const response = await api.setContactEmail(contactEmailDraft.trim())
      setContactEmail(response.data.contact_email || contactEmailDraft.trim())
      setContactEmailEditing(false)
      setContactEmailDraft('')
      notifyApiKeyStatusChanged()
    } catch (err) {
      setContactEmailError(formatApiError(err.response?.data?.detail, 'Failed to save contact email'))
    } finally {
      setContactEmailSaving(false)
    }
  }

  const handleContactEmailDelete = async () => {
    try {
      setContactEmailSaving(true)
      setContactEmailError(null)
      await api.deleteContactEmail()
      setContactEmail('')
      setContactEmailDraft('')
      setContactEmailEditing(false)
      notifyApiKeyStatusChanged()
    } catch (err) {
      setContactEmailError(formatApiError(err.response?.data?.detail, 'Failed to remove contact email'))
    } finally {
      setContactEmailSaving(false)
    }
  }

  // Paperclip key handlers — same shape as SS but no separate
  // /validate endpoint (Paperclip has no public validate API).
  const handlePcSave = async () => {
    if (!pcApiKey.trim()) {
      setPcError('API key cannot be empty')
      return
    }
    try {
      setPcIsSaving(true)
      setPcError(null)
      if (multiuser) {
        setKey('paperclip', pcApiKey.trim())
        refreshPcKeyStatus()
      } else {
        await api.setPaperclipKey(pcApiKey.trim())
        deleteKey('paperclip')
        setPcServerHasKey(true)
      }
      setPcIsEditing(false)
      setPcApiKey('')
      notifyApiKeyStatusChanged()
      logger.info('SettingsPanel', 'Paperclip API key saved')
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to save Paperclip key', err)
      setPcError(err.response?.data?.detail || 'Failed to save API key')
    } finally {
      setPcIsSaving(false)
    }
  }

  const handlePcDelete = async () => {
    setPcIsSaving(true)
    try {
      if (multiuser) {
        deleteKey('paperclip')
        refreshPcKeyStatus()
      } else {
        await api.deletePaperclipKey()
        deleteKey('paperclip')
        setPcServerHasKey(false)
      }
      setPcIsEditing(false)
      setPcApiKey('')
      setPcError(null)
      notifyApiKeyStatusChanged()
      logger.info('SettingsPanel', 'Paperclip API key removed')
    } catch (err) {
      logger.error('SettingsPanel', 'Failed to delete Paperclip key', err)
    } finally {
      setPcIsSaving(false)
    }
  }

  const handlePcCancel = () => {
    setPcIsEditing(false)
    setPcApiKey('')
    setPcError(null)
  }

  // Accounts & Teams — the single, always-reachable entry point for sign-in
  // and team management, even in the single-user desktop build. Multi-user mode
  // (OAuth login + Teams) is enabled server-side via REFCHECKER_MULTIUSER=true
  // plus OAuth client credentials; the frontend cannot flip that flag, so when
  // it is off we explain exactly how to turn it on instead of faking a session.
  const accent = 'var(--color-accent, #3b82f6)'

  const PROVIDER_META = {
    google: { label: 'Continue with Google', login: loginWithGoogle },
    github: { label: 'Continue with GitHub', login: loginWithGithub },
    microsoft: { label: 'Continue with Microsoft', login: loginWithMicrosoft },
  }

  const renderAccountsSection = () => {
    // State A — auth enabled AND signed in: show the account + a path to Teams.
    if (authRequired && authUser) {
      const initials = (authUser.name || authUser.email || '?')
        .split(' ').map((w) => w[0]).join('').slice(0, 2).toUpperCase()
      return (
        <div className="space-y-4">
          <div className="flex items-center gap-3 py-2">
            {authUser.avatar_url ? (
              <img src={authUser.avatar_url} alt={authUser.name || 'User avatar'} className="w-12 h-12 rounded-full object-cover" />
            ) : (
              <div className="w-12 h-12 rounded-full flex items-center justify-center text-sm font-semibold" style={{ backgroundColor: accent, color: 'var(--sv-text-on-primary)' }}>
                {initials}
              </div>
            )}
            <div className="min-w-0">
              {authUser.name && <div className="font-medium truncate" style={{ color: 'var(--color-text-primary)' }}>{authUser.name}</div>}
              {authUser.email && <div className="text-sm truncate" style={{ color: 'var(--color-text-secondary)' }}>{authUser.email}</div>}
              {authUser.provider && <div className="text-xs mt-0.5 capitalize" style={{ color: 'var(--color-text-muted, #9ca3af)' }}>Signed in via {authUser.provider}</div>}
            </div>
          </div>

          <div className="py-3 border-t" style={{ borderColor: 'var(--color-border)' }}>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Teams</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Create a team and add or remove members from the <strong>Teams</strong> menu in the header
              (the people icon, top-right). Members share checks and a team activity log.
            </div>
          </div>

          <div className="pt-1">
            <button
              type="button"
              onClick={() => { authLogout(); closeSettings() }}
              className="px-3 py-1.5 rounded-lg text-sm font-medium border"
              style={{ borderColor: 'var(--color-error, #ef4444)', color: 'var(--color-error, #ef4444)' }}
            >
              Sign out
            </button>
          </div>
        </div>
      )
    }

    // State B — auth enabled but signed out: surface the OAuth sign-in buttons
    // right here so the user can reach login without hunting for it.
    if (authRequired && authProviders.length > 0) {
      return (
        <div className="space-y-4">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Sign in</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Accounts are enabled on this server. Sign in to sync your checks and manage teams.
            </div>
          </div>
          <div className="flex flex-col gap-2 max-w-sm">
            {authProviders.map((p) => {
              const meta = PROVIDER_META[p]
              if (!meta) return null
              return (
                <button
                  key={p}
                  type="button"
                  onClick={() => meta.login()}
                  className="w-full px-4 py-2.5 rounded-lg text-sm font-medium border"
                  style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
                >
                  {meta.label}
                </button>
              )
            })}
          </div>
          <div className="text-xs" style={{ color: 'var(--color-text-muted, #9ca3af)' }}>
            After signing in, the <strong>Teams</strong> menu appears in the header for creating teams and managing members.
          </div>
        </div>
      )
    }

    // State C — single-user desktop default: accounts/teams are off. Be honest
    // about why, and explain exactly how to enable them (no fake logged-in state).
    return (
      <div className="space-y-4">
        <div
          className="rounded-lg p-3 text-sm border"
          style={{ borderColor: 'var(--color-border)', backgroundColor: 'var(--color-bg-primary)', color: 'var(--color-text-secondary)' }}
        >
          <strong style={{ color: 'var(--color-text-primary)' }}>You're in single-user mode.</strong>{' '}
          This desktop build runs locally with no account — all your checks stay on this machine.
          Sign-in (Google / GitHub / Microsoft) and Teams are <strong>opt-in</strong> and require enabling
          multi-user mode on the server, so they're hidden by default.
        </div>

        <div>
          <div className="font-medium mb-2" style={{ color: 'var(--color-text-primary)' }}>Enable accounts &amp; Teams</div>
          {/* Actionable in-app enablement: enter OAuth creds + flip the switch,
              the backend persists it and the app relaunches in multi-user mode. */}
          <EnableAccountsForm accent={accent} repoUrl={REPO_URL} />
        </div>
      </div>
    )
  }

  // Ids are the deep-link names used by openSettings(section); labels follow the design.
  const navItems = [
    { id: 'General', label: 'General' },
    { id: 'LLM', label: 'Language models' },
    { id: 'API Keys', label: 'API keys' },
    { id: 'Accounts', label: 'Accounts & teams' },
  ]
  const dbPathDirty = dbPathLocal !== (settings.db_path?.value || '')
  const cacheDirDirty = cacheDirLocal !== (settings.cache_dir?.value || '')

  const renderGeneralSection = () => (
    <>
      <div className="sv-settings__box">
        {/* App updates — only meaningful inside the Tauri desktop app */}
        {isTauri() && (
          <SettingsRow title="App updates" hint={appVersion ? `Currently on v${appVersion}` : 'Check the manifest for a newer signed build.'}
            control={<div className="sv-settings__buttons">
              <button type="button" className="no-hover-fx sv-settings__button" onClick={handleCheckForUpdates} disabled={updateChecking}>
                {updateChecking ? 'Checking…' : 'Check for updates'}
              </button>
              <button type="button" className="no-hover-fx sv-settings__button" onClick={handleShowReleaseNotes}>Show changes</button>
            </div>}>
            {updateStatus && <p className={'sv-settings__message sv-settings__message--' + updateStatus.kind}>{updateStatus.text}</p>}
          </SettingsRow>
        )}

        {!multiuser && (
          <SettingsRow title="Authenticated sources"
            hint={authenticatedBrowser?.active
              ? `Browser session open${authenticatedBrowser.domain ? ` for ${authenticatedBrowser.domain}` : ''}.`
              : 'No authenticated source browser is currently open.'}
            detail={'When a reference requires sign-in, use "Sign in and retry" on its card. Passwords and MFA stay in the browser; its dedicated local profile can be reused by other protected sites.'}
            control={authenticatedBrowser?.active && (
              <button type="button" className="no-hover-fx sv-settings__button" onClick={closeAuthenticatedBrowser} disabled={authenticatedBrowserBusy}>
                {authenticatedBrowserBusy ? 'Closing...' : 'Close browser'}
              </button>
            )} />
        )}

        <SettingsRow title="Theme" controlId="settings-theme" hint="Light, dark, or the same as your system."
          control={<span className="sv-settings__select">
            <select id="settings-theme" className="sv-settings__field" value={theme} onChange={(e) => onThemeChange(e.target.value)}>
              <option value="system">System</option>
              <option value="dark">Dark</option>
              <option value="light">Light</option>
            </select>
            <ChevronDownIcon size={16} />
          </span>} />

        {settings.extraction_mode && (
          <SettingsRow title="Reference extraction" controlId="settings-extraction-mode" hint="Cascade tries the cheap method first and uses the language model only when needed."
            control={<span className="sv-settings__select">
              <select id="settings-extraction-mode" className="sv-settings__field" value={settings.extraction_mode.value || 'cascade'}
                onChange={(e) => handleSettingChange('extraction_mode', e.target.value)}>
                <option value="cascade">Cascade (cheap first)</option>
                <option value="llm-only">Language model only</option>
              </select>
              <ChevronDownIcon size={16} />
            </span>} />
        )}

        {/* Concurrency (single-user only) */}
        {!multiuser && (
          <SettingsRow title="Concurrent checks" controlId="settings-concurrent-checks"
            hint={`How many references are checked at the same time (${settings.max_concurrent_checks?.min ?? 1} to ${settings.max_concurrent_checks?.max ?? 20}). Until you change it, documents of a batch use 4.`}
            control={<input type="number" id="settings-concurrent-checks" className="sv-settings__field sv-settings__field--number"
              value={settings.max_concurrent_checks?.value ?? 6}
              min={settings.max_concurrent_checks?.min ?? 1}
              max={settings.max_concurrent_checks?.max ?? 20}
              onChange={(e) => handleSettingChange('max_concurrent_checks', e.target.value)} />} />
        )}

        {/* Local reference database status (multi-user admins only). The db_path
            editor below is single-user-only, so without this an admin on a
            hosted deployment has no way to tell whether the local Semantic
            Scholar database is present or how stale its snapshot is. */}
        {showDbStatus && (
          <SettingsRow title="Local reference databases" hint="Local lookups avoid the Semantic Scholar API and are far faster.">
          {dbStatusError && (
            <div className="text-xs mt-2" style={{ color: 'var(--color-error, #ef4444)' }}>
              Could not load database status: {dbStatusError}
            </div>
          )}
          {dbStatus && (
            <div className="mt-2 space-y-2">
              {dbStatus.databases.map((entry) => (
                <div
                  key={entry.database}
                  className="text-xs rounded-lg border p-2"
                  style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}
                >
                  <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
                    {entry.label} — {entry.exists ? 'present' : 'missing'}
                    {entry.exists && entry.size_bytes
                      ? ` (${(entry.size_bytes / 1e9).toFixed(1)} GB)`
                      : ''}
                  </div>
                  <div className="mt-0.5 break-all">{entry.path || 'not configured'}</div>
                  {entry.exists && entry.snapshot && (
                    <div
                      className="mt-0.5"
                      style={{
                        color: entry.snapshot_stale
                          ? 'var(--color-error, #ef4444)'
                          : 'var(--color-text-secondary)',
                      }}
                    >
                      Snapshot {entry.snapshot}
                      {entry.snapshot_age_days != null
                        ? ` (${Math.round(entry.snapshot_age_days)} days old${entry.snapshot_stale ? ' — not updating' : ''})`
                        : ''}
                    </div>
                  )}
                  {entry.exists && entry.ingest_complete === false && (
                    <div className="mt-0.5" style={{ color: 'var(--color-warning, #f59e0b)' }}>
                      Ingest incomplete — lookups still fall back to the API
                    </div>
                  )}
                  {entry.api_key_configured === false && (
                    <div className="mt-0.5" style={{ color: 'var(--color-error, #ef4444)' }}>
                      SEMANTIC_SCHOLAR_API_KEY is not set — the datasets API
                      rejects every refresh without it
                    </div>
                  )}
                  {entry.last_refresh?.status && (
                    <div
                      className="mt-0.5"
                      style={{
                        color: entry.last_refresh.status === 'failed'
                          ? 'var(--color-error, #ef4444)'
                          : 'var(--color-text-secondary)',
                      }}
                    >
                      Last refresh: {entry.last_refresh.status}
                      {entry.last_refresh.detail ? ` (${entry.last_refresh.detail})` : ''}
                    </div>
                  )}
                </div>
              ))}
              <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                {dbStatus.refresh_interval_hours
                  ? `Refreshing every ${dbStatus.refresh_interval_hours} h`
                  : 'Automatic refresh disabled'}
              </div>
              {dbStatus.disk && (
                <div
                  className="text-xs"
                  style={{
                    color: dbStatus.disk.free_bytes < 5e9
                      ? 'var(--color-error, #ef4444)'
                      : 'var(--color-text-secondary)',
                  }}
                >
                  Disk {(dbStatus.disk.free_bytes / 1e9).toFixed(1)} GB free of{' '}
                  {(dbStatus.disk.total_bytes / 1e9).toFixed(0)} GB
                  {dbStatus.disk.orphaned_staging_dirs?.length > 0
                    ? ` — ${dbStatus.disk.orphaned_staging_dirs.length} leftover refresh staging dir(s)`
                    : ''}
                </div>
              )}
            </div>
          )}
          </SettingsRow>
        )}

        {/* Local database directory (single-user only, rendered when the setting exists in the API response) */}
        {settings.db_path && !multiuser && (
          <SettingsRow title="Local reference databases" hint="Folder with the offline database pack."
            control={<>
              <input type="text" aria-label="Local reference databases folder" className="sv-settings__field" aria-invalid={dbPathError ? 'true' : undefined}
                value={dbPathLocal} placeholder="/path/to/local-databases"
                onChange={(e) => { setDbPathLocal(e.target.value); setDbPathError(null); setDbPathSuccess(null) }}
                onKeyDown={(e) => { if (e.key === 'Enter') handleDbPathSave() }} />
              <span className="sv-settings__field-links">
                <button type="button" className="no-hover-fx sv-link" onClick={() => handleAutoCreate('db_path')} disabled={dbPathSaving}
                  title="Create the default database directory under the app data dir and save it as the setting">Use default</button>
                {dbPathDirty && <button type="button" className="no-hover-fx sv-link" onClick={handleDbPathSave} disabled={dbPathSaving}
                  aria-label="Save the local reference databases folder">{dbPathSaving ? 'Saving…' : 'Save'}</button>}
              </span>
            </>}>
            {dbPathError && <p role="alert" className="sv-settings__message sv-settings__message--error">{dbPathError}</p>}
            {dbPathSuccess && <p className="sv-settings__message sv-settings__message--ok">{dbPathSuccess}</p>}
            {settings.db_path?.value && settings.db_path?.current_snapshot && (
              <p className="sv-settings__message">Current Semantic Scholar snapshot: {settings.db_path.current_snapshot}</p>
            )}
          {/* Build local databases — only useful in the single-user desktop
              flow, so it sits inside the same single-user-gated section. */}
          <div>
            <button
              onClick={() => setDbBuildOpen((v) => !v)}
              className="no-hover-fx sv-link sv-settings__more"
              aria-expanded={dbBuildOpen}
              type="button"
            >
              {dbBuildOpen ? 'Hide local database builder' : 'Build local databases (Semantic Scholar, DBLP, OpenAlex)'}
            </button>
          </div>

          {dbBuildOpen && (
            <div
              className="mt-3 p-3 rounded-lg border"
              style={{ borderColor: 'var(--color-border)', backgroundColor: 'var(--color-bg-primary)' }}
            >
              <div className="text-xs mb-2" style={{ color: 'var(--color-text-secondary)' }}>
                Runs the bundled <code>local_database_updater</code> against the directory above (or
                a default under the app data dir if blank). First builds can be large (multi-GB) and
                run in the background — close this panel anytime, status persists.
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 mb-3">
                {[
                  ['s2', 'Semantic Scholar'],
                  ['dblp', 'DBLP'],
                  ['openalex', 'OpenAlex'],
                ].map(([key, label]) => {
                  const state = dbBuildStatus[key]
                  return (
                    <label
                      key={key}
                      className="flex items-center gap-2 text-sm"
                      style={{ color: 'var(--color-text-primary)' }}
                    >
                      <input
                        type="checkbox"
                        checked={!!dbBuildPick[key]}
                        onChange={(e) => setDbBuildPick({ ...dbBuildPick, [key]: e.target.checked })}
                      />
                      <span className="flex-1">{label}</span>
                      {state && (
                        <span
                          className="text-xs px-2 py-0.5 rounded"
                          style={{
                            backgroundColor:
                              state.status === 'success' ? 'var(--color-success, #22c55e)' :
                              state.status === 'failed' ? 'var(--color-error, #ef4444)' :
                              state.status === 'cancelled' ? 'var(--color-warning, #f59e0b)' :
                              'var(--color-accent, #3b82f6)',
                            color: 'var(--sv-text-on-primary)',
                          }}
                        >
                          {state.status}
                        </span>
                      )}
                    </label>
                  )
                })}
              </div>

              <div className="flex items-center gap-2 mb-3">
                <label htmlFor="settings-openalex-minimum-year" className="text-sm" style={{ color: 'var(--color-text-primary)' }}>
                  OpenAlex minimum year
                </label>
                <input
                  type="number"
                  id="settings-openalex-minimum-year"
                  min="1900"
                  max="2100"
                  step="1"
                  value={dbBuildMinYear}
                  onChange={(e) => setDbBuildMinYear(e.target.value)}
                  className="px-2 py-1 rounded border text-sm"
                  style={{
                    width: '90px',
                    backgroundColor: 'var(--color-bg-primary)',
                    borderColor: 'var(--color-border)',
                    color: 'var(--color-text-primary)',
                  }}
                />
                <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                  (caps OpenAlex partitions to keep the dump manageable)
                </span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  onClick={handleDbBuildStart}
                  disabled={dbBuildStarting}
                  className="px-3 py-1.5 rounded-lg text-sm font-medium"
                  style={{
                    backgroundColor: 'var(--color-accent, #3b82f6)',
                    color: 'var(--sv-text-on-primary)',
                    opacity: dbBuildStarting ? 0.6 : 1,
                  }}
                  type="button"
                >
                  {dbBuildStarting ? 'Starting…' : 'Start build'}
                </button>
                {Object.entries(dbBuildStatus).some(([, s]) => s.status === 'running') && (
                  <span className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                    Building in background. Cancel a job from its tag above —
                    {' '}
                    {Object.entries(dbBuildStatus)
                      .filter(([, s]) => s.status === 'running')
                      .map(([k]) => (
                        <button
                          key={k}
                          onClick={() => handleDbBuildCancel(k)}
                          className="underline ml-1"
                          style={{ color: 'var(--color-accent, #3b82f6)' }}
                          type="button"
                        >
                          cancel {k}
                        </button>
                      ))}
                  </span>
                )}
              </div>

              {dbBuildError && (
                <div className="text-xs mt-2" style={{ color: 'var(--color-error, #ef4444)' }}>
                  {dbBuildError}
                </div>
              )}

              {Object.entries(dbBuildStatus).some(([, s]) => s.log_tail) && (
                <details className="mt-3">
                  <summary
                    className="text-xs cursor-pointer"
                    style={{ color: 'var(--color-text-secondary)' }}
                  >
                    Show last log lines per database
                  </summary>
                  {Object.entries(dbBuildStatus).map(([k, s]) =>
                    s.log_tail ? (
                      <div key={k} className="mt-2">
                        <div className="text-xs font-medium" style={{ color: 'var(--color-text-primary)' }}>{k}</div>
                        <pre
                          className="text-xs p-2 rounded overflow-x-auto"
                          style={{
                            backgroundColor: 'var(--color-bg-secondary)',
                            color: 'var(--color-text-secondary)',
                          }}
                        >{s.log_tail}</pre>
                      </div>
                    ) : null
                  )}
                </details>
              )}
            </div>
          )}
          </SettingsRow>
        )}

        {/* Cache directory (single-user only) */}
        {settings.cache_dir && !multiuser && (
          <SettingsRow title="Cache directory" hint="Where downloaded papers and results are kept."
            control={<>
              <input type="text" aria-label="Cache directory" className="sv-settings__field" aria-invalid={cacheDirError ? 'true' : undefined}
                value={cacheDirLocal} placeholder="/path/to/cache"
                onChange={(e) => { setCacheDirLocal(e.target.value); setCacheDirError(null); setCacheDirSuccess(null) }}
                onKeyDown={(e) => { if (e.key === 'Enter') handleCacheDirSave() }} />
              <span className="sv-settings__field-links">
                <button type="button" className="no-hover-fx sv-link" onClick={() => handleAutoCreate('cache_dir')} disabled={cacheDirSaving}
                  title="Create the default cache directory under the app data dir and save it as the setting">Use default</button>
                {cacheDirDirty && <button type="button" className="no-hover-fx sv-link" onClick={handleCacheDirSave} disabled={cacheDirSaving}
                  aria-label="Save the cache directory">{cacheDirSaving ? 'Saving…' : 'Save'}</button>}
              </span>
            </>}>
            {cacheDirError && <p role="alert" className="sv-settings__message sv-settings__message--error">{cacheDirError}</p>}
            {cacheDirSuccess && <p className="sv-settings__message sv-settings__message--ok">{cacheDirSuccess}</p>}
          </SettingsRow>
        )}

        {/* Diagnostics: a sanitized JSON report (env, backend health, settings,
            recent console) that the user can attach to a support request. */}
        <SettingsRow title="Diagnostics" hint="A report you can attach when you ask for support."
          control={<div className="sv-settings__buttons">
            <button type="button" className="no-hover-fx sv-settings__button sv-settings__button--icon" onClick={handleDownloadDiagnostics} disabled={diagBuilding}>
              Download<DownloadIcon size={16} />
            </button>
            <button type="button" className="no-hover-fx sv-settings__button" onClick={handlePreviewDiagnostics} disabled={diagBuilding}
              aria-expanded={diagPreviewOpen}>Preview report</button>
          </div>}>
          {diagBuilding && <p role="status" className="sv-settings__message">Collecting the report…</p>}
          {diagPreviewOpen && diagReport && (
            <div className="sv-settings__preview">
              {diagReport.error
                ? <p role="alert" className="sv-settings__message sv-settings__message--error">The report could not be collected: {diagReport.error}</p>
                : <p className="sv-settings__message">API keys, secrets and paths are redacted before display.</p>}
              <pre tabIndex={0} aria-label="Diagnostic report">{diagnosticsToText(diagReport)}</pre>
              <span className="sv-settings__field-links">
                <button type="button" className="no-hover-fx sv-link" onClick={handleCopyDiagnostics}>{diagCopied ? 'Copied' : 'Copy JSON'}</button>
                <button type="button" className="no-hover-fx sv-link" onClick={handleBuildDiagnostics} disabled={diagBuilding}>Collect again</button>
                <button type="button" className="no-hover-fx sv-link" onClick={handleOpenIssueWithDiagnostics}
                  title="Copies the report and opens a new GitHub issue to paste it into">Open issue with report</button>
              </span>
            </div>
          )}
        </SettingsRow>
      </div>

      <div className="sv-settings__box sv-settings__box--danger">
        <SettingsRow danger title="Clear cached files"
          hint="Deletes cached AI responses, the reference library and downloaded papers. Your checks, API keys and settings stay."
          control={<button type="button" className="no-hover-fx sv-settings__button sv-settings__button--danger" onClick={() => setCacheClearConfirm(true)} disabled={cacheClearLoading}>
            {cacheClearLoading ? 'Clearing…' : 'Clear cached files'}
          </button>}>
          {cacheClearSuccess && <p role="status" className="sv-settings__message sv-settings__message--ok">Cached files cleared. Run a check again to fill the cache.</p>}
          {cacheClearError && <p role="alert" className="sv-settings__message sv-settings__message--error">{cacheClearError}</p>}
        </SettingsRow>
      </div>

      {cacheClearConfirm && (
        <StartDialog title="Clear cached files" danger onClose={() => setCacheClearConfirm(false)} onSubmit={handleClearCachedFiles}>
          <p>This permanently deletes cached AI responses, the reference library and downloaded papers. Your checks, API keys and settings stay.</p>
        </StartDialog>
      )}
    </>
  )

  const renderLLMSection = () => (
    <div className="space-y-4">
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Configured LLMs
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          All selectors use the same configured LLM list. Add, edit, and remove configurations from any selector.
        </div>
      </div>

      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div id="llm-extraction-heading" className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Extraction LLM
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          Used to extract references from PDFs, URLs, and pasted text. Local vLLM and LM Studio are available for extraction in single-user local deployments.
        </div>
        <div className="mt-3 max-w-sm">
          <LLMSelector mode="extraction" labelledBy="llm-extraction-heading" />
        </div>
      </div>


      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div id="llm-chat-heading" className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Chat-with-PDF LLM
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          Used to answer questions about an article, grounded only in its own text. Works with any configured provider.
        </div>
        <div className="mt-3 max-w-sm">
          <LLMSelector mode="chat" labelledBy="llm-chat-heading" />
        </div>
      </div>

      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div id="llm-summarize-heading" className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Summarize LLM
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          Used to summarize an article, grounded only in its own text. Choose a different model from Chat if you prefer. Defaults to the Chat-with-PDF model until you pick one.
        </div>
        <div className="mt-3 max-w-sm">
          <LLMSelector mode="summarize" labelledBy="llm-summarize-heading" />
        </div>
      </div>

      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div id="llm-references-heading" className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Reference texts LLM
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          Will read the texts of attached reference files. Not used yet: a check does not read these files so far, but you can already choose the model. Defaults to the Chat-with-PDF model until you pick one.
        </div>
        <div className="mt-3 max-w-sm">
          <LLMSelector mode="references" labelledBy="llm-references-heading" />
        </div>
      </div>

      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
          Key Storage
        </div>
        <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
          {multiuser
            ? 'Multi-user web UI keys are retrieved from this encrypted browser cache for the local web interface and are not stored in the local database or on the server.'
            : 'Local web UI keys are encrypted in the local SourceVerifier database.'}
        </div>
      </div>
    </div>
  )

  const renderAPIKeysSection = () => (
    <div className="space-y-1">
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between mb-1">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>API Contact Email</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Sent with every request to Crossref, OpenAlex, Open Library, DBLP, ACL Anthology, EconBiz and the DNB, TIB and ZDB catalogues, so they can identify SourceVerifier. Crossref, OpenAlex and Open Library give identified clients a higher request allowance.
              {multiuser && ' Configured by the server in multi-user mode.'}
            </div>
          </div>
          {!contactEmailEditing && !multiuser && (
            <div className="flex items-center gap-2">
              <button onClick={() => { setContactEmailDraft(contactEmail); setContactEmailEditing(true); setContactEmailError(null) }} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-accent)' }}>
                {contactEmail ? 'Edit' : 'Set'}
              </button>
              {contactEmail && <button onClick={handleContactEmailDelete} disabled={contactEmailSaving} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-error)' }}>Remove</button>}
            </div>
          )}
        </div>
        {multiuser && contactEmail && <div className="text-xs" style={{ color: 'var(--color-text-muted)' }}>{contactEmail}</div>}
        {contactEmailEditing && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-2">
              <input type="email" value={contactEmailDraft} onChange={(e) => setContactEmailDraft(e.target.value)} placeholder="maintainer@example.org" className="flex-1 px-2 py-1.5 text-sm rounded border" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: contactEmailError ? 'var(--color-error)' : 'var(--color-border)', color: 'var(--color-text-primary)' }} disabled={contactEmailSaving} autoFocus onKeyDown={(e) => { if (e.key === 'Enter' && contactEmailDraft.trim()) handleContactEmailSave(); if (e.key === 'Escape') setContactEmailEditing(false) }} />
              <button onClick={handleContactEmailSave} disabled={contactEmailSaving || !contactEmailDraft.trim()} className="px-3 py-1.5 text-xs rounded cursor-pointer" style={{ backgroundColor: 'var(--color-accent)', color: 'var(--sv-text-on-primary)', opacity: contactEmailSaving || !contactEmailDraft.trim() ? 0.5 : 1 }}>Save</button>
              <button onClick={() => { setContactEmailEditing(false); setContactEmailError(null) }} disabled={contactEmailSaving} className="px-3 py-1.5 text-xs rounded border cursor-pointer" style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}>Cancel</button>
            </div>
            {contactEmailError && <div className="text-xs" style={{ color: 'var(--color-error)' }}>{contactEmailError}</div>}
          </div>
        )}
        {!contactEmailEditing && !multiuser && contactEmail && <div className="text-xs" style={{ color: 'var(--color-text-muted)' }}>{contactEmailStorage === 'environment' ? 'Provided by the environment.' : 'Saved locally and applied to the next check.'}</div>}
      </div>
      {/* Semantic Scholar API Key */}
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between mb-1">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Semantic Scholar API Key</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Optional. Increases rate limits for reference verification.
            </div>
            {multiuser && (
              <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
                {ssEnvKey
                  ? 'A server-provided key is active for all users. A key you set here is encrypted in this browser cache and overrides it for your checks.'
                  : 'Encrypted in this browser cache for the local web interface and not saved on the server.'}
              </div>
            )}
            {ssEnvLocked && (
              <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
                A server-provided key is active (SEMANTIC_SCHOLAR_API_KEY).
              </div>
            )}
          </div>
          {!ssIsEditing && !ssEnvLocked && (
            <div className="flex items-center gap-2">
              <button
                onClick={() => setSsIsEditing(true)}
                className="text-xs px-2 py-1 rounded cursor-pointer"
                style={{ color: 'var(--color-accent)' }}
              >
                {ssHasKey ? 'Edit' : 'Set'}
              </button>
              {(multiuser ? hasKey('semantic_scholar') : ssHasKey) && (
                <button
                  onClick={handleSsDelete}
                  disabled={ssIsSaving}
                  className="text-xs px-2 py-1 rounded cursor-pointer"
                  style={{ color: 'var(--color-error)' }}
                >
                  Remove
                </button>
              )}
            </div>
          )}
        </div>
        
        {ssIsEditing && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-2">
              <input
                type="password"
                value={ssApiKey}
                onChange={(e) => setSsApiKey(e.target.value)}
                placeholder="Enter API key…"
                className="flex-1 px-2 py-1.5 text-sm rounded border"
                style={{
                  backgroundColor: 'var(--color-bg-primary)',
                  borderColor: ssError ? 'var(--color-error)' : 'var(--color-border)',
                  color: 'var(--color-text-primary)',
                }}
                disabled={ssIsSaving || ssIsValidating}
                autoFocus
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && ssApiKey.trim()) handleSsSave()
                  if (e.key === 'Escape') handleSsCancel()
                }}
              />
              <button
                onClick={handleSsSave}
                disabled={ssIsSaving || ssIsValidating || !ssApiKey.trim()}
                className="px-3 py-1.5 text-xs rounded cursor-pointer"
                style={{ backgroundColor: 'var(--color-accent)', color: 'var(--sv-text-on-primary)', opacity: ssIsSaving || ssIsValidating || !ssApiKey.trim() ? 0.5 : 1 }}
              >
                {ssIsValidating ? '…' : ssIsSaving ? '…' : 'Save'}
              </button>
              <button
                onClick={handleSsCancel}
                disabled={ssIsSaving || ssIsValidating}
                className="px-3 py-1.5 text-xs rounded border cursor-pointer"
                style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}
              >
                Cancel
              </button>
            </div>
            {ssError && (
              <div className="text-xs" style={{ color: 'var(--color-error)' }}>
                {ssError}
              </div>
            )}
          </div>
        )}
      </div>
      {/* Google Books is key-gated and runs only after every earlier metadata source. */}
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between mb-1">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Google Books API Key</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Optional. Used only for book citations when all other configured databases return no sufficiently complete result.
              {multiuser && (gbEnvKey
                ? ' A server-provided key is active; a browser key overrides it for your checks.'
                : ' Stored in this browser only.')}
              {gbEnvLocked ? ' A server-provided key is active (GOOGLE_BOOKS_API_KEY).' : ''}
            </div>
          </div>
          {!gbIsEditing && !gbEnvLocked && (
            <div className="flex items-center gap-2">
              <button onClick={() => setGbIsEditing(true)} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-accent)' }}>
                {gbHasKey ? 'Edit' : 'Set'}
              </button>
              {(multiuser ? hasKey('google_books') : gbHasKey) && (
                <button onClick={handleGbDelete} disabled={gbIsSaving} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-error)' }}>Remove</button>
              )}
            </div>
          )}
        </div>
        {gbIsEditing && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-2">
              <input
                type="password"
                value={gbApiKey}
                onChange={(e) => setGbApiKey(e.target.value)}
                placeholder="Enter Google Books API key…"
                className="flex-1 px-2 py-1.5 text-sm rounded border"
                style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: gbError ? 'var(--color-error)' : 'var(--color-border)', color: 'var(--color-text-primary)' }}
                disabled={gbIsSaving || gbIsValidating}
                autoFocus
                onKeyDown={(e) => { if (e.key === 'Enter' && gbApiKey.trim()) handleGbSave(); if (e.key === 'Escape') handleGbCancel() }}
              />
              <button onClick={handleGbSave} disabled={gbIsSaving || gbIsValidating || !gbApiKey.trim()} className="px-3 py-1.5 text-xs rounded cursor-pointer" style={{ backgroundColor: 'var(--color-accent)', color: 'var(--sv-text-on-primary)', opacity: gbIsSaving || gbIsValidating || !gbApiKey.trim() ? 0.5 : 1 }}>
                {gbIsValidating || gbIsSaving ? '…' : 'Save'}
              </button>
              <button onClick={handleGbCancel} disabled={gbIsSaving || gbIsValidating} className="px-3 py-1.5 text-xs rounded border cursor-pointer" style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}>Cancel</button>
            </div>
            {gbError && <div className="text-xs" style={{ color: 'var(--color-error)' }}>{gbError}</div>}
          </div>
        )}
      </div>
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between mb-1">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Springer Nature API Key</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Optional. Uses Springer Nature publisher metadata and rejects book-review records as matches for the underlying book.
              {multiuser && !snEnvKey ? ' A server administrator must configure this key.' : ''}
              {snEnvKey ? ' A server-provided key is active.' : ''}
            </div>
          </div>
          {!snIsEditing && (
            <div className="flex items-center gap-2">
              {!multiuser && !snEnvKey && (
                <button onClick={() => setSnIsEditing(true)} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-accent)' }}>
                  {snHasKey ? 'Edit' : 'Set'}
                </button>
              )}
              {!multiuser && snHasKey && !snEnvKey && (
                <button onClick={handleSnDelete} disabled={snIsSaving} className="text-xs px-2 py-1 rounded cursor-pointer" style={{ color: 'var(--color-error)' }}>Remove</button>
              )}
            </div>
          )}
        </div>
        {snIsEditing && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-2">
              <input
                type="password"
                value={snApiKey}
                onChange={(e) => setSnApiKey(e.target.value)}
                placeholder="Enter Springer Nature API key..."
                className="flex-1 px-2 py-1.5 text-sm rounded border"
                style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: snError ? 'var(--color-error)' : 'var(--color-border)', color: 'var(--color-text-primary)' }}
                disabled={snIsSaving || snIsValidating}
                autoFocus
                onKeyDown={(e) => { if (e.key === 'Enter' && snApiKey.trim()) handleSnSave(); if (e.key === 'Escape') handleSnCancel() }}
              />
              <button onClick={handleSnSave} disabled={snIsSaving || snIsValidating || !snApiKey.trim()} className="px-3 py-1.5 text-xs rounded cursor-pointer" style={{ backgroundColor: 'var(--color-accent)', color: 'var(--sv-text-on-primary)', opacity: snIsSaving || snIsValidating || !snApiKey.trim() ? 0.5 : 1 }}>
                {snIsValidating || snIsSaving ? 'Checking...' : 'Save'}
              </button>
              <button onClick={handleSnCancel} disabled={snIsSaving || snIsValidating} className="px-3 py-1.5 text-xs rounded border cursor-pointer" style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}>Cancel</button>
            </div>
            {snError && <div className="text-xs" style={{ color: 'var(--color-error)' }}>{snError}</div>}
          </div>
        )}
      </div>
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between">
          <div>
            <label htmlFor="settings-open-library-delay" className="block font-medium" style={{ color: 'var(--color-text-primary)' }}>Open Library Rate Limit</label>
            <div id="settings-open-library-delay-hint" className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Minimum delay between Open Library requests. Use 0.34 s or more with a contact email; anonymous requests remain limited to 1.0 s.
            </div>
          </div>
          <div className="flex items-center gap-2 ml-4">
            <input type="number" id="settings-open-library-delay" aria-describedby="settings-open-library-delay-hint" min="0.34" max="10" step="0.01" value={settings?.open_library_rate_limit_delay?.value ?? 1.0} onChange={(e) => { const value = parseFloat(e.target.value); if (!isNaN(value) && value >= 0.34) updateSetting('open_library_rate_limit_delay', value) }} className="w-20 px-2 py-1 text-sm rounded border text-right" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <span className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>s</span>
          </div>
        </div>
      </div>
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between">
          <div>
            <label htmlFor="settings-google-books-delay" className="block font-medium" style={{ color: 'var(--color-text-primary)' }}>Google Books Request Delay</label>
            <div id="settings-google-books-delay-hint" className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Minimum delay in seconds between final-resort Google Books requests. The active quota is shown in your Google Cloud project.
            </div>
          </div>
          <div className="flex items-center gap-2 ml-4">
            <input type="number" id="settings-google-books-delay" aria-describedby="settings-google-books-delay-hint" min="0" max="10" step="0.1" value={settings?.google_books_rate_limit_delay?.value ?? 1.0} onChange={(e) => { const value = parseFloat(e.target.value); if (!isNaN(value) && value >= 0) updateSetting('google_books_rate_limit_delay', value) }} className="w-20 px-2 py-1 text-sm rounded border text-right" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <span className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>s</span>
          </div>
        </div>
      </div>
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between gap-4">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>Magazine fallback</div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Query Google Books for explicitly identified magazines only after every earlier source fails. Scholarly journal articles remain excluded.
            </div>
          </div>
          <input
            type="checkbox"
            aria-label="Enable Google Books magazine fallback"
            checked={String(settings?.google_books_include_magazines?.value ?? true).toLowerCase() === 'true'}
            onChange={(e) => updateSetting('google_books_include_magazines', e.target.checked)}
            className="h-4 w-4 shrink-0"
          />
        </div>
      </div>
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between">
          <div>
            <label htmlFor="settings-dblp-delay" className="block font-medium" style={{ color: 'var(--color-text-primary)' }}>DBLP Request Delay</label>
            <div id="settings-dblp-delay-hint" className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Minimum delay between DBLP requests, shared by all checks. The public SPARQL service requires at least 10 seconds. Default: 10 s.
            </div>
          </div>
          <div className="flex items-center gap-2 ml-4">
            <input type="number" id="settings-dblp-delay" aria-describedby="settings-dblp-delay-hint" min="10" max="60" step="0.1" value={settings?.dblp_rate_limit_delay?.value ?? 10} onChange={(e) => { const value = parseFloat(e.target.value); if (!isNaN(value) && value >= 10 && value <= 60) updateSetting('dblp_rate_limit_delay', value) }} className="w-20 px-2 py-1 text-sm rounded border text-right" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <span className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>s</span>
          </div>
        </div>
      </div>
      {/* Semantic Scholar Rate Limit */}
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between">
          <div>
            <label htmlFor="settings-semantic-scholar-delay" className="block font-medium" style={{ color: 'var(--color-text-primary)' }}>
              Semantic Scholar Rate Limit
            </label>
            <div id="settings-semantic-scholar-delay-hint" className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Minimum delay between API requests (seconds). Must be ≥ 1.0 s. Default: 1.1 s.
            </div>
          </div>
          <div className="flex items-center gap-2 ml-4">
            <input
                type="number"
                id="settings-semantic-scholar-delay"
                aria-describedby="settings-semantic-scholar-delay-hint"
                min="1.0"
                max="10.0"
                step="0.1"
                value={settings?.ss_rate_limit_delay?.value ?? 1.1}
                onChange={(e) => {
                  const val = parseFloat(e.target.value);
                  if (!isNaN(val) && val >= 1.0) {
                    updateSetting('ss_rate_limit_delay', val);
                  }
                }}
                className="w-20 px-2 py-1 text-sm rounded border text-right"
                style={{
                  backgroundColor: 'var(--color-bg-primary)',
                  borderColor: 'var(--color-border)',
                  color: 'var(--color-text-primary)',
                }}
            />
            <span className="text-sm" style={{ color: 'var(--color-text-secondary)' }}>s</span>
          </div>
        </div>
      </div>
        {/* Paperclip API Key — OPTIONAL biomedical full-text +
          arXiv secondary verification tier. In multi-user mode the
          key stays in the browser cache and is sent per request; in
          single-user mode it is stored locally and restored on restart. */}
      <div className="py-3 border-b" style={{ borderColor: 'var(--color-border)' }}>
        <div className="flex items-center justify-between mb-1">
          <div>
            <div className="font-medium" style={{ color: 'var(--color-text-primary)' }}>
              Paperclip API Key
            </div>
            <div className="text-sm mt-0.5" style={{ color: 'var(--color-text-secondary)' }}>
              Optional. Activates a secondary biomedical full-text + arXiv lookup tier
              (PMC, bioRxiv, medRxiv, arXiv) on top of OpenAlex / CrossRef / Semantic
              Scholar. Get a key at{' '}
              <a
                href="https://paperclip.gxl.ai/keys"
                target="_blank"
                rel="noopener noreferrer"
                style={{ color: 'var(--color-link, #3b82f6)' }}
              >paperclip.gxl.ai/keys</a>.
              {' '}The next check picks it up automatically.
              {multiuser && (pcEnvKey
                ? ' A server-provided key is active for all users; a key you set here is stored in this browser only and overrides it for your checks.'
                : ' Stored in this browser only.')}
              {pcEnvLocked ? ' A server-provided key is active (PAPERCLIP_API_KEY).' : ''}
            </div>
          </div>
          {!pcIsEditing && !pcEnvLocked && (
            <div className="flex items-center gap-2">
              <button
                onClick={() => setPcIsEditing(true)}
                className="text-xs px-2 py-1 rounded cursor-pointer"
                style={{ color: 'var(--color-accent)' }}
              >
                {pcHasKey ? 'Edit' : 'Set'}
              </button>
              {(multiuser ? hasKey('paperclip') : pcHasKey) && (
                <button
                  onClick={handlePcDelete}
                  disabled={pcIsSaving}
                  className="text-xs px-2 py-1 rounded cursor-pointer"
                  style={{ color: 'var(--color-error)' }}
                >
                  Remove
                </button>
              )}
            </div>
          )}
        </div>

        {pcIsEditing && (
          <div className="mt-2 space-y-2">
            <div className="flex gap-2">
              <input
                type="password"
                value={pcApiKey}
                onChange={(e) => setPcApiKey(e.target.value)}
                placeholder="Enter Paperclip API key…"
                className="flex-1 px-2 py-1.5 text-sm rounded border"
                style={{
                  backgroundColor: 'var(--color-bg-primary)',
                  borderColor: pcError ? 'var(--color-error)' : 'var(--color-border)',
                  color: 'var(--color-text-primary)',
                }}
                disabled={pcIsSaving}
                autoFocus
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && pcApiKey.trim()) handlePcSave()
                  if (e.key === 'Escape') handlePcCancel()
                }}
              />
              <button
                onClick={handlePcSave}
                disabled={pcIsSaving || !pcApiKey.trim()}
                className="px-3 py-1.5 text-xs rounded cursor-pointer"
                style={{
                  backgroundColor: 'var(--color-accent)',
                  color: 'var(--sv-text-on-primary)',
                  opacity: pcIsSaving || !pcApiKey.trim() ? 0.5 : 1,
                }}
              >
                {pcIsSaving ? '…' : 'Save'}
              </button>
              <button
                onClick={handlePcCancel}
                disabled={pcIsSaving}
                className="px-3 py-1.5 text-xs rounded border cursor-pointer"
                style={{ borderColor: 'var(--color-border)', color: 'var(--color-text-secondary)' }}
              >
                Cancel
              </button>
            </div>
            {pcError && (
              <div className="text-xs" style={{ color: 'var(--color-error)' }}>
                {pcError}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  )

  const activeLabel = navItems.find((n) => n.id === activeSection)?.label || activeSection

  return (
    <main id={mainId} className="sv-page sv-settings" aria-labelledby="settings-heading">
      <div className="sv-page__column">
        <div className="sv-page__head sv-settings__head">
          <h1 id="settings-heading" className="sv-page__title sv-page__heading" tabIndex={-1} ref={headingRef}>Settings</h1>
          <button type="button" className="no-hover-fx sv-page__close" onClick={closeSettings} aria-label="Close settings" title="Close settings (Esc)">
            <CloseIcon size={20} />
          </button>
        </div>
        <div className="sv-settings__layout">
          <nav className="sv-settings__nav" aria-label="Settings sections">
            {navItems.map(item => (
              <button key={item.id} type="button" className="no-hover-fx sv-settings__nav-item"
                aria-current={activeSection === item.id ? 'page' : undefined} onClick={() => setActiveSection(item.id)}>{item.label}</button>
            ))}
            <p className="sv-settings__version">
              {appVersion && <span>Desktop v{appVersion}</span>}
              <span>{appVersion ? 'Engine' : 'Version'} {version || '—'}</span>
            </p>
          </nav>

          <section className="sv-settings__content" aria-label={activeLabel}>
            {isLoading ? (
              <p role="status" className="sv-page__status">Loading settings…</p>
            ) : (
              <>
                {activeSection === 'General' && renderGeneralSection()}
                {activeSection === 'LLM' && <div className="sv-settings__box sv-settings__legacy">{renderLLMSection()}</div>}
                {activeSection === 'API Keys' && <div className="sv-settings__box sv-settings__legacy">{renderAPIKeysSection()}</div>}
                {activeSection === 'Accounts' && <div className="sv-settings__box sv-settings__legacy">{renderAccountsSection()}</div>}
              </>
            )}
          </section>
        </div>
      </div>
    </main>
  )
}
