import { useState, useEffect, useCallback, useRef } from 'react'
import { Theme } from '@carbon/react/es/components/Theme/index.js'
import ShellMenuButton from './components/Shell/ShellMenuButton'
import AppHeader from './components/Shell/AppHeader'
import LeftRail from './components/Shell/LeftRail'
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
import HelpPage from './components/Pages/HelpPage'
import { HelpIcon } from './components/Shell/ShellIcons'
import RouteError from './components/common/RouteError'
import { DatabaseAvailabilityHeader } from './components/DatabaseAvailability/DatabaseAvailability'
import { logger } from './utils/logger'
import { useAuthStore } from './stores/useAuthStore'
import { useSettingsStore } from './stores/useSettingsStore'
import { useStyleStore } from './stores/useStyleStore'
import { useHistoryStore } from './stores/useHistoryStore'
import { useCheckStore } from './stores/useCheckStore'
import { useHistoryBootstrap } from './hooks/useHistoryBootstrap'
import { routeChain, useCheckRouting } from './hooks/useCheckRouting'
import { appPageFromPath } from './utils/checkRoute'

/**
 * "Skip to content": focus the same visible main as the fragment target.
 */
function skipToContent(event) {
  event.preventDefault()
  const main = document.getElementById('main')
  if (!main || main.closest('[hidden], .hidden')) return
  if (!main.hasAttribute('tabindex')) main.setAttribute('tabindex', '-1')
  main.focus()
}

function App() {
  const [theme, setTheme] = useState(() => {
    const saved = localStorage.getItem('refchecker-theme')
    return saved || 'system'
  })

  const [systemDark, setSystemDark] = useState(() => window.matchMedia('(prefers-color-scheme: dark)').matches)
  const actualTheme = theme === 'system' ? (systemDark ? 'dark' : 'light') : theme

  // Auth state
  const { user, authRequired, isLoading: authLoading, init: initAuth, logout } = useAuthStore()
  const loadStylePreferences = useStyleStore(s => s.loadPreferences)
  const openSettings = useSettingsStore(s => s.openSettings)
  useHistoryBootstrap()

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
  const [uploadFolder, setUploadFolder] = useState(null)
  const [checkNavigation, requestCheckNavigation] = useState(0)
  const selectCheck = useHistoryStore(state => state.selectCheck)
  const ensureNewCheck = useHistoryStore(state => state.ensureNewRefcheckItem)
  const { entry, navigate: navigateRoute, openOverlay, closeOverlay, showSelectedWorkspace } = useCheckRouting(
    !authLoading && (!authRequired || !!user),
  )
  const chain = routeChain(entry)
  const basePath = chain.at(-1).pathname
  const pages = chain.map(({ pathname }) => appPageFromPath(pathname))
  const [page] = pages
  const section = pages.at(-1)
  const foldersOpen = section === 'folders'
  const canOpenStatistics = !authRequired || !!user?.is_admin
  const statisticsOpen = canOpenStatistics && pages.includes('statistics')
  const checkWorkspaceVisible = page === 'checks' || page === 'library'
  const pageOpener = useRef(null)
  const helpLink = useRef(null)
  const wasHelpPage = useRef(false)

  const openExternalCheck = (id) => {
    const pathname = '/check/' + id
    pageOpener.current = null
    navigateRoute(pathname, { replace: window.location.pathname === pathname })
    void selectCheck(id, { verifyAccess: true })
  }
  const pageOpen = pages.includes('settings') || pages.includes('statistics')
  useEffect(() => {
    if (pageOpen) return
    const opener = pageOpener.current
    pageOpener.current = null
    if (opener?.isConnected && opener.offsetParent !== null) opener.focus()
  }, [pageOpen])
  useEffect(() => {
    const revealPanel = wasHelpPage.current && (page === 'settings' || page === 'statistics')
    wasHelpPage.current = page === 'help'
    // Mounted panels do not refocus on reveal. Help’s own Back and Escape
    // already focus the Help link, so keep that focus when they were used.
    if (revealPanel && document.activeElement !== helpLink.current) {
      document.querySelector('#main h1')?.focus()
    }
  }, [page])
  useEffect(() => { setSidebarOpen(false) }, [entry.pathname])
  useEffect(() => {
    if (basePath !== '/') setUploadFolder(null)
  }, [basePath])

  const openSettingsPage = () => {
    pageOpener.current = document.activeElement
    openSettings()
  }
  const openStatisticsPage = () => {
    pageOpener.current = document.activeElement
    openOverlay('/stats')
  }
  const closeSettingsPage = () => closeOverlay('/settings', { includeAbove: true })
  const closeStatisticsPage = () => closeOverlay('/stats', { includeAbove: true })
  const openHelpPage = (event) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    if (page !== 'help') openOverlay('/help')
  }
  const closeHelpPage = () => {
    closeOverlay('/help')
    helpLink.current?.focus()
  }
  const toggleSettings = () => (page === 'settings' ? closeSettingsPage() : openSettingsPage())
  const toggleStatistics = () => (page === 'statistics' ? closeStatisticsPage() : openStatisticsPage())
  const showFolders = () => { setUploadFolder(null); navigateRoute('/folders') }
  // "Recent checks" is the start page: input card plus the list of checks.
  const showChecks = () => {
    if (foldersOpen) requestCheckNavigation(value => value + 1)
    setUploadFolder(null)
    setSidebarOpen(false)
    navigateRoute('/')
    ensureNewCheck()
    if (useCheckStore.getState().status !== 'checking') useCheckStore.getState().reset()
    selectCheck(-1)
  }
  const navigate = (target) => {
    // Going to a section is not "closing": focus stays with the chosen tab.
    pageOpener.current = null
    setSidebarOpen(false)
    if (target === 'folders') showFolders()
    else if (target === 'library') navigateRoute('/library')
    else showChecks()
  }
  const uploadToFolder = ({ id, name }) => {
    setUploadFolder({ id, name })
    navigateRoute('/')
    ensureNewCheck()
    selectCheck(-1)
  }
  const closeSidebar = useCallback(() => setSidebarOpen(false), [])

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

  const carbonTheme = actualTheme === 'dark' ? 'g100' : 'g10'

  return (
    <Theme theme={carbonTheme} className="sv-shell flex h-screen" style={{ backgroundColor: 'var(--color-bg-primary)' }}>
      <a href="#main" className="sv-skip-link" onClick={skipToContent}>Skip to content</a>

      {/* Sidebar */}
      <Sidebar mobileOpen={sidebarOpen} onMobileClose={closeSidebar} onNavigate={navigate} section={page}
        onOpenSettings={openSettingsPage} onLogout={authRequired && user ? logout : undefined} />
      
      {/* Main Content */}
      <div className="flex-1 flex flex-col overflow-hidden">
        <LiveWebSocketManager />
        <ReferenceSearchManager />
        <AppHeader
          section={page}
          onNavigate={navigate}
          menuButton={<ShellMenuButton expanded={sidebarOpen} onClick={() => setSidebarOpen(true)} />}
          databases={<DatabaseAvailabilityHeader />}
          // Single-user mode has no user menu; the local operator already has
          // full database access, so the header opens the Statistics page directly.
          onOpenStatistics={!authRequired ? toggleStatistics : undefined}
          statisticsOpen={page === 'statistics'}
        >
          <a href="/help" ref={helpLink} className="sv-header__icon-button" onClick={openHelpPage}
            aria-label="Help & support" title="Help & support" aria-current={page === 'help' ? 'page' : undefined}>
            <HelpIcon size={18} />
          </a>
          {/* Teams switcher and user menu (only rendered when auth is enabled + signed in) */}
          {authRequired && user && (
            <div className="sv-header__account">
              <TeamMenu onOpenCheck={openExternalCheck} />
              <UserMenu onOpenAdmin={openStatisticsPage} />
            </div>
          )}
        </AppHeader>
        
        {/* Main Panel */}
        {(page === 'not-found' || (page === 'statistics' && !canOpenStatistics)) && (
          <main id="main"><RouteError denied={page === 'statistics'} onBack={showChecks} /></main>
        )}
        {page === 'help' && <HelpPage mainId="main" returnPath={entry.below?.pathname ?? '/'} onBack={closeHelpPage} />}
        <div hidden={!checkWorkspaceVisible} className={checkWorkspaceVisible ? 'contents' : 'hidden'}>
          <MainPanel mainId={checkWorkspaceVisible ? 'main' : undefined} checkNavigation={checkNavigation} uploadFolder={uploadFolder} onCancelFolderUpload={showFolders}
            onStartCheck={showChecks}
            view={section === 'library' ? 'seen' : null}
            onViewChange={(view) => view === 'seen' ? navigateRoute('/library') : showSelectedWorkspace()}
            onFolderUploadStarted={(folderId) => setUploadFolder((current) => current?.id === folderId ? null : current)} />
        </div>
        {/* The views below stay mounted (hidden) under an open page, so an open
            folder, a statistics drill-down or unsaved settings input survive. */}
        {foldersOpen && <div className={page === 'folders' ? 'min-h-0 flex flex-1' : 'hidden'}>
          <MyFolders mainId={page === 'folders' ? 'main' : undefined} onUpload={uploadToFolder} onOpenCheck={openExternalCheck} />
        </div>}
        {/* Settings page (rail / menu / deep links through useSettingsStore); renders nothing while closed */}
        <div className={page === 'settings' ? 'min-h-0 flex flex-1' : 'hidden'}>
          <SettingsPanel mainId={page === 'settings' ? 'main' : undefined} theme={theme} onThemeChange={handleThemeChange} />
        </div>
        {/* Statistics page (local operator or admin user menu; the API enforces admin access) */}
        {statisticsOpen && <div className={page === 'statistics' ? 'min-h-0 flex flex-1' : 'hidden'}>
          <AdminPanel mainId={page === 'statistics' && canOpenStatistics ? 'main' : undefined} open onClose={closeStatisticsPage} />
        </div>}
      </div>

      {/* Rail after the page in the DOM: its controls sit at the bottom left, so
          they come last in the tab order; CSS `order` keeps it on the left. */}
      <LeftRail onOpenSettings={toggleSettings} settingsOpen={page === 'settings'} onLogout={authRequired && user ? logout : undefined} />

      {/* Debug Panel */}
      <DebugPanel />

    </Theme>
  )
}

export default App
