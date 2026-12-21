import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const auth = vi.hoisted(() => ({ state: null }))
const history = vi.hoisted(() => ({ selectCheck: vi.fn(), clearSelection: vi.fn(), ensureNewRefcheckItem: vi.fn(), selectedCheckId: -1 }))

vi.mock('@carbon/react/es/components/Theme/index.js', () => ({ Theme: ({ children, className }) => <div className={className}>{children}</div> }))
vi.mock('./components/MainPanel/MainPanel', () => ({ default: ({ mainId, view }) => <main id={mainId} aria-label="check workspace" data-view={view ?? 'checks'} /> }))
vi.mock('./components/Shell/MyFolders', () => ({ default: ({ mainId }) => <main id={mainId} aria-label="My folders" /> }))
vi.mock('./components/Admin/AdminPanel', () => ({
  default: ({ mainId, open, onClose }) => (open ? <main id={mainId} aria-label="Statistics"><h1 tabIndex={-1}>Statistics</h1><button type="button" onClick={onClose}>Close statistics</button></main> : null),
}))
vi.mock('./components/Settings/SettingsPanel', async () => {
  const { useSettingsStore } = await import('./stores/useSettingsStore')
  function SettingsPanel({ mainId }) {
    const { isSettingsOpen, initialSection, closeSettings } = useSettingsStore()
    return isSettingsOpen ? <main id={mainId} aria-label="Settings" data-section={initialSection ?? 'General'}><h1 tabIndex={-1}>Settings</h1><button type="button" onClick={closeSettings}>Close settings</button></main> : null
  }
  return { default: SettingsPanel }
})
vi.mock('./components/DebugPanel', () => ({ default: () => null }))
vi.mock('./components/LiveWebSocketManager', () => ({ default: () => null }))
vi.mock('./components/ReferenceSearchManager', () => ({ default: () => null }))
vi.mock('./components/Auth/LoginPage', () => ({ default: () => <p>Login page</p> }))
vi.mock('./components/Auth/TeamMenu', () => ({
  default: ({ onOpenCheck }) => <button type="button" onClick={() => onOpenCheck?.(52)}>Open shared fixture check</button>,
}))
vi.mock('./components/Auth/UserMenu', () => ({
  default: ({ onOpenAdmin }) => (auth.state.user?.is_admin ? <button type="button" onClick={onOpenAdmin}>Open statistics from the user menu</button> : null),
}))
vi.mock('./components/DatabaseAvailability/DatabaseAvailability', () => ({ DatabaseAvailabilityHeader: () => null }))
vi.mock('./hooks/useHistoryBootstrap', () => ({ useHistoryBootstrap: () => {} }))
vi.mock('./stores/useAuthStore', () => ({ useAuthStore: (select) => (select ? select(auth.state) : auth.state) }))
vi.mock('./stores/useStyleStore', () => ({ useStyleStore: (select) => select({ loadPreferences: () => {} }) }))
vi.mock('./stores/useHistoryStore', () => ({
  useHistoryStore: Object.assign((select) => select(history), {
    getState: () => history,
    subscribe: () => () => {},
  }),
}))
vi.mock('./stores/useCheckStore', () => ({ useCheckStore: { getState: () => ({ status: 'idle', reset: () => {} }) } }))
vi.mock('./utils/logger', () => ({ logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() } }))

import App from './App'
import { useSettingsStore } from './stores/useSettingsStore'

// Tabs and rail are hidden below the lg breakpoint by CSS, and jsdom has no
// desktop viewport: the hidden landmarks are looked up by their label attribute.
const any = { hidden: true }
const nav = (label) => document.querySelector('nav[aria-label="' + label + '"]')
const tab = (name) => within(nav('SourceVerifier sections')).getByRole('button', { name, ...any })
const rail = (name) => within(nav('Application')).getByRole('button', { name, ...any })
const shown = (name) => {
  const main = screen.queryByRole('main', { name, ...any })
  return !!main && !main.closest('.hidden')
}
const currentTabs = () => ['Recent checks', 'My folders', 'Reference library'].filter(name => tab(name).getAttribute('aria-current') === 'page')

const helpLink = () => screen.getByRole('link', { name: 'Help & support' })

beforeEach(() => {
  window.history.replaceState(null, '', '/')
  vi.clearAllMocks()
  auth.state = { user: null, authRequired: false, isLoading: false, init: () => {}, logout: vi.fn() }
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) })))
  useSettingsStore.setState({ isSettingsOpen: false, initialSection: null })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('App shell pages', () => {
  it('restores Folders on reload and traverses Folders and Library in browser history', async () => {
    const app = render(<App />)
    fireEvent.click(tab('My folders'))
    expect(window.location.pathname).toBe('/folders')
    app.unmount()
    render(<App />)
    expect(shown('My folders')).toBe(true)
    fireEvent.click(tab('Reference library'))
    expect(window.location.pathname).toBe('/library')
    window.history.back()
    await waitFor(() => expect(shown('My folders')).toBe(true))
    expect(window.location.pathname).toBe('/folders')
    window.history.forward()
    await waitFor(() => expect(currentTabs()).toEqual(['Reference library']))
    expect(window.location.pathname).toBe('/library')
  })

  it.each([
    ['/library', () => expect(currentTabs()).toEqual(['Reference library'])],
    ['/stats', () => expect(shown('Statistics')).toBe(true)],
    ['/settings', () => expect(shown('Settings')).toBe(true)],
    ['/help', () => expect(screen.getByRole('main', { name: 'Help' })).toBeVisible()],
  ])('restores the shell view on a direct link to %s', async (path, assertView) => {
    window.history.replaceState(null, '', path + '?keep=yes#anchor')
    render(<App />)
    await waitFor(assertView)
    expect(window.location.href.endsWith(path + '?keep=yes#anchor')).toBe(true)
  })

  it('routes Help from Library and lets a first-steps action return from Settings to Library', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(helpLink())
    expect(window.location.pathname).toBe('/help')
    expect(currentTabs()).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: /Add a Semantic Scholar key/ }))
    expect(window.location.pathname).toBe('/settings')
    expect(screen.getByRole('main', { name: 'Settings' })).toHaveAttribute('data-section', 'API Keys')
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    window.history.back()
    await waitFor(() => expect(currentTabs()).toEqual(['Reference library']))
    expect(window.location.pathname).toBe('/library')
  })

  it('returns from Help to the Settings page underneath it', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(rail('Settings'))
    fireEvent.click(helpLink())
    expect(window.location.pathname).toBe('/help')
    expect(shown('Settings')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Back to previous view' }))
    await waitFor(() => expect(shown('Settings')).toBe(true))
    expect(helpLink()).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Close settings' }))
    await waitFor(() => expect(window.location.pathname).toBe('/library'))
    expect(shown('Settings')).toBe(false)
  })

  it('closes back to Library after a Help shortcut inside Settings changes the section', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(rail('Settings'))
    fireEvent.click(helpLink())
    fireEvent.click(screen.getByRole('button', { name: /Add a Semantic Scholar key/ }))
    expect(screen.getByRole('main', { name: 'Settings' })).toHaveAttribute('data-section', 'API Keys')
    fireEvent.click(screen.getByRole('button', { name: 'Close settings' }))
    await waitFor(() => expect(window.location.pathname).toBe('/library'))
    expect(shown('Settings')).toBe(false)
  })

  it('reveals the open Settings section again when Help repeats the same first-steps action', async () => {
    render(<App />)
    fireEvent.click(helpLink())
    fireEvent.click(screen.getByRole('button', { name: /Add a language model key/ }))
    expect(shown('Settings')).toBe(true)
    fireEvent.click(helpLink())
    expect(shown('Settings')).toBe(false)
    const entries = window.history.length
    const shortcut = screen.getByRole('button', { name: /Add a language model key/ })
    shortcut.focus()
    fireEvent.click(shortcut)
    await waitFor(() => expect(shown('Settings')).toBe(true))
    expect(window.location.pathname).toBe('/settings')
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    expect(screen.getByRole('main', { name: 'Settings' })).toHaveAttribute('data-section', 'LLM')
    expect(screen.getByRole('heading', { name: 'Settings', level: 1 })).toHaveFocus()
    expect(window.history.length).toBe(entries)
    fireEvent.click(screen.getByRole('button', { name: 'Close settings' }))
    await waitFor(() => expect(window.location.pathname).toBe('/'))
    expect(shown('check workspace')).toBe(true)
  })

  it('returns to the Settings page under Help from the rail without stacking a second one', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(rail('Settings'))
    fireEvent.click(helpLink())
    expect(shown('Settings')).toBe(false)
    const entries = window.history.length
    fireEvent.click(rail('Settings'))
    await waitFor(() => expect(shown('Settings')).toBe(true))
    expect(window.location.pathname).toBe('/settings')
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    expect(window.history.length).toBe(entries)
    fireEvent.click(rail('Settings'))
    await waitFor(() => expect(window.location.pathname).toBe('/library'))
    expect(shown('Settings')).toBe(false)
  })

  it('returns to Statistics under Help and closes it to the workspace, not to Help', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    const statistics = screen.getByRole('button', { name: 'Statistics' })
    fireEvent.click(statistics)
    fireEvent.click(helpLink())
    expect(shown('Statistics')).toBe(false)
    statistics.focus()
    fireEvent.click(statistics)
    await waitFor(() => expect(shown('Statistics')).toBe(true))
    expect(screen.getByRole('heading', { name: 'Statistics', level: 1 })).toHaveFocus()
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Close statistics' }))
    await waitFor(() => expect(window.location.pathname).toBe('/library'))
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    expect(screen.queryByRole('main', { name: 'Statistics', ...any })).not.toBeInTheDocument()
  })

  it('replaces Help when Statistics is opened from it, so closing leads to the workspace', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(helpLink())
    const entries = window.history.length
    fireEvent.click(screen.getByRole('button', { name: 'Statistics' }))
    expect(shown('Statistics')).toBe(true)
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    expect(window.history.length).toBe(entries)
    fireEvent.click(screen.getByRole('button', { name: 'Close statistics' }))
    await waitFor(() => expect(window.location.pathname).toBe('/library'))
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
  })

  it('closes Help with Escape along its return path and focuses the Help link', async () => {
    render(<App />)
    fireEvent.click(tab('Reference library'))
    fireEvent.click(rail('Settings'))
    fireEvent.click(helpLink())
    fireEvent.keyDown(document.activeElement, { key: 'Escape' })
    await waitFor(() => expect(shown('Settings')).toBe(true))
    expect(window.location.pathname).toBe('/settings')
    expect(screen.queryByRole('main', { name: 'Help' })).toBeNull()
    expect(helpLink()).toHaveFocus()
  })

  it('does not close Help on Escape while the mobile menu is open', () => {
    render(<App />)
    fireEvent.click(helpLink())
    const menu = screen.getByRole('button', { name: 'Open menu' })
    fireEvent.click(menu)
    expect(menu).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(menu, { key: 'Escape' })
    expect(window.location.pathname).toBe('/help')
    expect(screen.getByRole('main', { name: 'Help' })).toBeVisible()
  })

  it('has a named Help page and a deterministic fallback after a direct link and a reload', () => {
    window.history.replaceState(null, '', '/help')
    const app = render(<App />)
    expect(screen.getByRole('heading', { level: 1, name: 'Help' })).toBeVisible()
    app.unmount()
    render(<App />)
    expect(helpLink()).toHaveAttribute('href', '/help')
    expect(helpLink()).toHaveAttribute('aria-current', 'page')
    const main = screen.getByRole('main', { name: 'Help' })
    expect(screen.getAllByRole('main')).toEqual([main])
    fireEvent.click(screen.getByRole('link', { name: 'Skip to content' }))
    expect(main).toHaveFocus()
    fireEvent.click(within(main).getByRole('link', { name: 'Back to recent checks' }))
    expect(window.location.pathname).toBe('/')
    expect(shown('check workspace')).toBe(true)
  })

  it('keeps Help tied to the originating check across reload and history traversal', async () => {
    window.history.replaceState({ refcheckerBatchId: 'fixture-batch' }, '', '/check/42')
    const app = render(<App />)
    await waitFor(() => expect(history.selectCheck).toHaveBeenCalledWith(42, { verifyAccess: true, batchId: 'fixture-batch' }))
    fireEvent.click(helpLink())
    expect(screen.getByRole('heading', { level: 1, name: 'Help' })).toHaveFocus()
    expect(shown('check workspace')).toBe(false)
    app.unmount()
    history.selectCheck.mockClear()
    render(<App />)
    expect(window.location.pathname).toBe('/help')
    await waitFor(() => expect(history.selectCheck).toHaveBeenCalledWith(42, { verifyAccess: true, batchId: 'fixture-batch' }))
    fireEvent.click(screen.getByRole('button', { name: 'Back to check' }))
    await waitFor(() => expect(window.location.pathname).toBe('/check/42'))
    expect(shown('check workspace')).toBe(true)
    act(() => window.history.forward())
    await waitFor(() => expect(shown('Help')).toBe(true))
  })

  it('explains an unknown route and links back to Recent checks', () => {
    window.history.replaceState(null, '', '/does-not-exist')
    render(<App />)
    expect(screen.getByRole('heading', { name: 'Page not found' })).toBeVisible()
    expect(screen.getByText('This address does not match a SourceVerifier page.')).toBeVisible()
    fireEvent.click(screen.getByRole('link', { name: 'Back to recent checks' }))
    expect(window.location.pathname).toBe('/')
    expect(shown('check workspace')).toBe(true)
  })

  it('opens Settings as a page from the rail and returns to the view below on a second click', async () => {
    render(<App />)
    fireEvent.click(tab('My folders'))
    expect(shown('My folders')).toBe(true)
    const settings = rail('Settings')
    settings.focus()
    fireEvent.click(settings)
    expect(shown('Settings')).toBe(true)
    expect(shown('My folders')).toBe(false)
    expect(screen.getByRole('main', { name: 'My folders', ...any })).toBeInTheDocument()
    expect(currentTabs()).toEqual([])
    expect(settings).toHaveAttribute('aria-current', 'page')
    expect(window.location.pathname).toBe('/settings')
    fireEvent.click(settings)
    await waitFor(() => expect(window.location.pathname).toBe('/folders'))
    expect(shown('Settings')).toBe(false)
    expect(shown('My folders')).toBe(true)
    expect(currentTabs()).toEqual(['My folders'])
    expect(settings).not.toHaveAttribute('aria-current')
  })

  it('closes Settings with its own close control and keeps the selected check', async () => {
    render(<App />)
    fireEvent.click(rail('Settings'))
    fireEvent.click(screen.getByRole('button', { name: 'Close settings' }))
    await waitFor(() => expect(window.location.pathname).toBe('/'))
    expect(shown('Settings')).toBe(false)
    expect(shown('check workspace')).toBe(true)
    expect(history.selectCheck).not.toHaveBeenCalled()
    expect(history.ensureNewRefcheckItem).not.toHaveBeenCalled()
  })

  it('shows a deep link into Settings from anywhere, above Statistics', async () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Statistics' }))
    expect(shown('Statistics')).toBe(true)
    act(() => { useSettingsStore.getState().openSettings('API Keys') })
    expect(shown('Settings')).toBe(true)
    expect(screen.getByRole('main', { name: 'Settings' })).toHaveAttribute('data-section', 'API Keys')
    expect(shown('Statistics')).toBe(false)
    act(() => { useSettingsStore.getState().closeSettings() })
    await waitFor(() => expect(shown('Statistics')).toBe(true))
  })

  it('offers Statistics in the header to the local operator only, as a toggle', async () => {
    render(<App />)
    const statistics = screen.getByRole('button', { name: 'Statistics' })
    fireEvent.click(statistics)
    expect(shown('Statistics')).toBe(true)
    expect(shown('check workspace')).toBe(false)
    expect(statistics).toHaveAttribute('aria-current', 'page')
    expect(currentTabs()).toEqual([])
    expect(window.location.pathname).toBe('/stats')
    fireEvent.click(statistics)
    await waitFor(() => expect(window.location.pathname).toBe('/'))
    expect(screen.queryByRole('main', { name: 'Statistics', ...any })).not.toBeInTheDocument()
    expect(shown('check workspace')).toBe(true)
    expect(currentTabs()).toEqual(['Recent checks'])
  })

  it('gives a signed-in admin Statistics through the user menu and a way back', async () => {
    auth.state = { ...auth.state, authRequired: true, user: { name: 'Ada', is_admin: true } }
    render(<App />)
    expect(screen.queryByRole('button', { name: 'Statistics' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Open statistics from the user menu' }))
    expect(shown('Statistics')).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Close statistics' }))
    await waitFor(() => expect(window.location.pathname).toBe('/'))
    expect(screen.queryByRole('main', { name: 'Statistics', ...any })).not.toBeInTheDocument()
    expect(shown('check workspace')).toBe(true)
  })

  it('returns from Library when a shared check is selected again', () => {
    auth.state = { ...auth.state, authRequired: true, user: { name: 'Bob' } }
    history.selectedCheckId = 52
    try {
      render(<App />)
      fireEvent.click(tab('Reference library'))
      fireEvent.click(screen.getByRole('button', { name: 'Open shared fixture check' }))
      expect(currentTabs()).toEqual(['Recent checks'])
      expect(history.selectCheck).toHaveBeenLastCalledWith(52, { verifyAccess: true })
    } finally {
      history.selectedCheckId = -1
    }
  })

  it('gives other signed-in users no way to Statistics', () => {
    auth.state = { ...auth.state, authRequired: true, user: { name: 'Bob', is_admin: false } }
    render(<App />)
    expect(screen.queryByRole('button', { name: 'Statistics' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Open statistics from the user menu' })).not.toBeInTheDocument()
    expect(screen.queryByRole('main', { name: 'Statistics', ...any })).not.toBeInTheDocument()
  })

  it('does not open the admin panel from a Statistics URL for a non-admin', () => {
    auth.state = { ...auth.state, authRequired: true, user: { name: 'Bob', is_admin: false } }
    window.history.replaceState(null, '', '/stats')
    render(<App />)
    expect(shown('Statistics')).toBe(false)
    expect(screen.getByRole('heading', { name: 'Access denied' })).toBeVisible()
  })

  it('shows only the login page when sign-in is required and nobody is signed in', () => {
    auth.state = { ...auth.state, authRequired: true, user: null }
    render(<App />)
    expect(screen.getByText('Login page')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Statistics' })).not.toBeInTheDocument()
    expect(nav('Application')).toBeNull()
  })

  it('leaves both pages when a section tab is chosen', () => {
    render(<App />)
    fireEvent.click(screen.getByRole('button', { name: 'Statistics' }))
    fireEvent.click(rail('Settings'))
    expect(shown('Settings')).toBe(true)
    fireEvent.click(tab('Reference library'))
    expect(shown('Settings')).toBe(false)
    expect(screen.queryByRole('main', { name: 'Statistics', ...any })).not.toBeInTheDocument()
    expect(currentTabs()).toEqual(['Reference library'])
    expect(screen.getByRole('main', { name: 'check workspace' })).toHaveAttribute('data-view', 'seen')
  })
})

describe('App shell keyboard order (B32/V6)', () => {
  const focusables = () => [...document.querySelectorAll('a[href], button:not([disabled])')]
    .filter(element => !element.closest('[inert], [hidden], .hidden'))

  it('starts the tab order with a skip link and keeps the rail after the page content', () => {
    render(<App />)
    const order = focusables()
    expect(order[0]).toBe(screen.getByRole('link', { name: 'Skip to content' }))
    const settings = rail('Settings')
    expect(order.indexOf(tab('Recent checks'))).toBeGreaterThan(0)
    expect(order.indexOf(settings)).toBeGreaterThan(order.indexOf(tab('Recent checks')))
    expect(screen.getByRole('main', { name: 'check workspace', ...any }).compareDocumentPosition(settings)
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('suppresses fragment navigation when no main is visible', () => {
    render(<App />)
    for (const main of document.querySelectorAll('main')) main.hidden = true
    expect(fireEvent.click(screen.getByRole('link', { name: 'Skip to content' }))).toBe(false)
  })

  it('points to a unique visible main before and after route changes', async () => {
    render(<App />)
    const link = screen.getByRole('link', { name: 'Skip to content' })
    const matches = () => document.querySelectorAll(link.getAttribute('href'))
    expect([...matches()]).toEqual([screen.getByRole('main', { name: 'check workspace', ...any })])
    fireEvent.click(tab('My folders'))
    await waitFor(() => expect(shown('My folders')).toBe(true))
    expect([...matches()]).toEqual([screen.getByRole('main', { name: 'My folders', ...any })])
  })

  it('moves focus to the visible page with the skip link', async () => {
    render(<App />)
    fireEvent.click(screen.getByRole('link', { name: 'Skip to content' }))
    expect(screen.getByRole('main', { name: 'check workspace', ...any })).toHaveFocus()
    fireEvent.click(tab('My folders'))
    await waitFor(() => expect(shown('My folders')).toBe(true))
    fireEvent.click(screen.getByRole('link', { name: 'Skip to content' }))
    expect(screen.getByRole('main', { name: 'My folders', ...any })).toHaveFocus()
  })
})
