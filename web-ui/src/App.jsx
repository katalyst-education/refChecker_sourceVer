import { useState, useEffect, useCallback } from 'react'
import { Theme } from '@carbon/react/es/components/Theme/index.js'
import ShellMenuButton from './components/Shell/ShellMenuButton'
import MyFolders from './components/Shell/MyFolders'
import Sidebar from './components/Sidebar/Sidebar'
import MainPanel from './components/MainPanel/MainPanel'
import DebugPanel from './components/DebugPanel'
import LiveWebSocketManager from './components/LiveWebSocketManager'
import ReferenceSearchManager from './components/ReferenceSearchManager'
import SettingsPanel from './components/Settings/SettingsPanel'
import LoginPage from './components/Auth/LoginPage'
import UserMenu from './components/Auth/UserMenu'
import AdminPanel from './components/Admin/AdminPanel'
import TeamMenu from './components/Auth/TeamMenu'
import SupportMenu from './components/common/SupportMenu'
import { DatabaseAvailabilityHeader } from './components/DatabaseAvailability/DatabaseAvailability'
import { logger } from './utils/logger'
import { useAuthStore } from './stores/useAuthStore'
import { useSettingsStore } from './stores/useSettingsStore'
import { isTauri, openExternal } from './utils/tauriBridge'
import { useStyleStore } from './stores/useStyleStore'

const UPSTREAM_GITHUB_URL = 'https://github.com/markrussinovich/refchecker'
import { useHistoryStore } from './stores/useHistoryStore'

function App() {
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem('refchecker-theme')
    return saved || 'system'
  })

  const [systemDark, setSystemDark] = useState(() => window.matchMedia('(prefers-color-scheme: dark)').matches)
  const actualTheme = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme

  // Auth state
  const { user, authRequired, isLoading: authLoading, init: initAuth } = useAuthStore()
  const loadStylePreferences = useStyleStore(s => s.loadPreferences)
  // Lets the header open Settings straight to the Accounts & Teams pane — the
  // canonical entry point for sign-in/teams, reachable even in single-user mode.
  const openSettings = useSettingsStore(s => s.openSettings)
  // Admin dashboard visibility. Kept in App rather than a store because the
  // user menu is the only thing that opens it.
  const [adminOpen, setAdminOpen] = useState(false)

  // Initialise auth once on mount
  useEffect(() => {
    initAuth()
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (authLoading) return
    if (authRequired && !user) return
    loadStylePreferences({ seedFromLocal: !authRequired })
  }, [authLoading, authRequired, user, loadStylePreferences])

  useEffect(() => {
    logger.debug('App', `Theme changed to: ${theme}`)
    
    document.documentElement.classList.toggle('dark', actualTheme === 'dark')
    localStorage.setItem('refchecker-theme', theme)
  }, [theme, actualTheme])

  // Listen for system theme changes when in 'system' mode
  useEffect(() => {
    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')
    const handleChange = (event) => setSystemDark(event.matches)
    mediaQuery.addEventListener('change', handleChange)
    return () => mediaQuery.removeEventListener('change', handleChange)
  }, [])

  const handleThemeChange = (newTheme) => {
    setTheme(newTheme)
  }

  // Mobile sidebar drawer state
  const [sidebarOpen, setSidebarOpen] = useState(false)
  const [foldersOpen, setFoldersOpen] = useState(false)
  const [uploadFolder, setUploadFolder] = useState(null)
  const [recentToFile, setRecentToFile] = useState(null)
  const [checkNavigation, requestCheckNavigation] = useState(0)
  const selectCheck = useHistoryStore((state) => state.selectCheck)
  const clearCheckSelection = useHistoryStore((state) => state.clearSelection)
  const ensureNewCheck = useHistoryStore((state) => state.ensureNewRefcheckItem)
  const showFolders = () => { setUploadFolder(null); setRecentToFile(null); setFoldersOpen(true); setSidebarOpen(false) }
  const fileRecentCheck = (check) => { showFolders(); setRecentToFile({ check }) }
  const showChecks = () => {
    if (foldersOpen) requestCheckNavigation((value) => value + 1)
    setUploadFolder(null)
    setFoldersOpen(false)
    setSidebarOpen(false)
  }
  const uploadToFolder = ({ id, name }) => {
    setUploadFolder({ id, name })
    setFoldersOpen(false)
    setSidebarOpen(false)
    ensureNewCheck()
    selectCheck(-1)
  }
  const closeSidebar = useCallback(() => setSidebarOpen(false), [])

  // Auto-close mobile sidebar when a history item is selected
  const selectedCheckId = useHistoryStore(state => state.selectedCheckId)
  useEffect(() => {
    setSidebarOpen(false)
  }, [selectedCheckId])

  // Global Cmd+Opt+I / Ctrl+Shift+I shortcut to open DevTools in
  // signed/release Tauri builds. WebKit's default DevTools shortcut
  // is blocked on signed macOS apps, leaving users unable to inspect
  // the console — which broke our ability to diagnose drag-drop
  // failures over the v0.7.32–v0.7.39 cycle. The custom Tauri command
  // `open_devtools` (registered in main.rs, compiled in via the
  // `devtools` cargo feature in v0.7.40) routes around the limitation.
  useEffect(() => {
    if (!window.__TAURI_INTERNALS__?.invoke) return
    const onKey = (e) => {
      const mac = (e.metaKey && e.altKey && (e.key === 'i' || e.key === 'I'))
      const win = (e.ctrlKey && e.shiftKey && (e.key === 'I' || e.key === 'i'))
      if (mac || win) {
        e.preventDefault()
        window.__TAURI_INTERNALS__.invoke('open_devtools').catch((err) => {
          console.warn('open_devtools failed', err)
        })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  // Only show auth loading spinner if we already know auth is required
  // (avoids blocking the entire UI while checking providers in single-user mode)
  if (authLoading && authRequired) {
    return (
      <div
        className="flex h-screen items-center justify-center"
        style={{ backgroundColor: 'var(--color-bg-primary)' }}
      >
        <svg className="animate-spin w-8 h-8 text-blue-500" viewBox="0 0 24 24" fill="none">
          <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
          <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
        </svg>
      </div>
    )
  }

  // When auth is required and no user is logged in, show the login page
  if (authRequired && !user) {
    return <LoginPage />
  }

  return (
    <div className="flex h-screen" style={{ backgroundColor: 'var(--color-bg-primary)' }}>
      {/* Sidebar */}
      <Sidebar mobileOpen={sidebarOpen} onMobileClose={closeSidebar} onOpenFolders={showFolders} onOpenChecks={showChecks} onFileRecentCheck={fileRecentCheck} foldersOpen={foldersOpen} />
      
      {/* Main Content */}
      <div className="flex-1 flex flex-col overflow-hidden">
        <LiveWebSocketManager />
        <ReferenceSearchManager />
        {/* Header */}
        <header 
          className="h-14 flex items-center justify-between px-4 lg:px-6 border-b"
          style={{ 
            backgroundColor: 'var(--color-bg-secondary)',
            borderColor: 'var(--color-border)'
          }}
        >
          <div className="flex items-center gap-2 lg:gap-3">
            <Theme theme={actualTheme === 'dark' ? 'g100' : 'g10'} className="lg:hidden bg-transparent">
              <ShellMenuButton expanded={sidebarOpen} onClick={() => setSidebarOpen(true)} />
            </Theme>
            {/* SourceVerifier Icon */}
            <svg 
              className="w-8 h-8 flex-shrink-0"
              viewBox="0 0 100 100" 
              xmlns="http://www.w3.org/2000/svg"
            >
              <rect width="100" height="100" rx="15" fill="#3b82f6"/>
              <path d="M25 30h50M25 50h40M25 70h30" stroke="white" strokeWidth="8" strokeLinecap="round"/>
              <circle cx="75" cy="70" r="12" fill="#10b981"/>
              <path d="M70 70l4 4 8-8" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" fill="none"/>
            </svg>
            <h1 
              className="text-xl font-semibold header-title-text"
              style={{ color: 'var(--color-text-primary)' }}
            >
              SourceVerifier
            </h1>
          </div>
          <div className="flex items-center gap-2 lg:gap-4">
            <DatabaseAvailabilityHeader />
            <a
              href={UPSTREAM_GITHUB_URL}
              target="_blank"
              rel="noopener noreferrer"
              onClick={(e) => {
                if (!isTauri()) return
                if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return
                e.preventDefault()
                openExternal(UPSTREAM_GITHUB_URL)
              }}
              className="header-github-link text-gray-400 hover:text-gray-200 transition-colors"
              title="View SourceVerifier on GitHub"
            >
              <svg className="w-6 h-6" fill="currentColor" viewBox="0 0 24 24">
                <path fillRule="evenodd" clipRule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482A10.019 10.019 0 0022 12.017C22 6.484 17.522 2 12 2z" />
              </svg>
            </a>
            {/* Help & support: GitHub issue + email the maintainers */}
            <SupportMenu />
            {/* Teams switcher/menu (only visible when auth is enabled + signed in) */}
            <TeamMenu />
            {/* Accounts & Teams entry point — always reachable. When auth is
                enabled but signed out, it's an explicit "Sign in" button; in
                single-user desktop mode it opens the pane explaining how to
                enable accounts + teams. Hidden once a user is signed in
                (UserMenu takes over below). */}
            {!(authRequired && user) && (
              <button
                type="button"
                onClick={() => openSettings('Accounts')}
                className="text-gray-400 hover:text-gray-200 transition-colors flex items-center gap-1.5"
                aria-label={authRequired ? 'Sign in' : 'Accounts and teams'}
                title={authRequired ? 'Sign in' : 'Accounts & Teams'}
              >
                <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
                </svg>
                {authRequired && (
                  <span className="hidden sm:inline text-sm font-medium">Sign in</span>
                )}
              </button>
            )}
            {/* Admin dashboard. In hosted mode this lives in the user menu; in
                single-user mode there is no user menu, and the local operator
                already has unrestricted access to the same database, so expose
                it directly. */}
            {!authRequired && (
              <button
                type="button"
                onClick={() => setAdminOpen(true)}
                className="text-gray-400 hover:text-gray-200 transition-colors"
                aria-label="Admin dashboard"
                title="Admin dashboard"
              >
                <svg className="w-6 h-6" fill="none" stroke="currentColor" strokeWidth="2" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M3 3v18h18M7 15l3-4 3 3 5-7" />
                </svg>
              </button>
            )}
            {/* User menu (only visible when auth is enabled + signed in) */}
            <UserMenu onOpenAdmin={() => setAdminOpen(true)} />
          </div>
        </header>
        
        {/* Main Panel */}
        <div className={foldersOpen ? 'hidden' : 'contents'}>
          <MainPanel checkNavigation={checkNavigation} uploadFolder={uploadFolder} onCancelFolderUpload={showFolders}
            onFolderUploadStarted={(folderId) => setUploadFolder((current) => current?.id === folderId ? null : current)} />
        </div>
        {foldersOpen && <Theme theme={actualTheme === 'dark' ? 'g100' : 'g10'} className="min-h-0 flex flex-1">
          <MyFolders recentToFile={recentToFile} onBack={showChecks} onUpload={uploadToFolder} onOpenCheck={(id) => { showChecks(); clearCheckSelection(); selectCheck(id) }} />
        </Theme>}
      </div>

      {/* Debug Panel */}
      <DebugPanel />

      {/* Settings Panel Modal */}
      <SettingsPanel theme={theme} onThemeChange={handleThemeChange} />

      {/* Admin dashboard (opened from the user menu; admin-only) */}
      <AdminPanel open={adminOpen} onClose={() => setAdminOpen(false)} />
    </div>
  )
}

export default App
