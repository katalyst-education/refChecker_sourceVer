import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { expectHeadingOutline } from '../../test/headingOutline'
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  multiuser: false,
  user: { is_admin: true },
  settings: {},
  updateSetting: vi.fn(), fetchSettings: vi.fn(), closeSettings: vi.fn(),
  collectDiagnostics: vi.fn(), clearCachedFiles: vi.fn(), autoCreatePath: vi.fn(),
  keyStatus: () => Promise.resolve({ data: { has_key: false, storage: 'database' } }),
}))

vi.mock('../../stores/useSettingsStore', () => ({
  useSettingsStore: () => ({
    settings: mocks.settings, isLoading: false, version: '1.2.3', isSettingsOpen: true, initialSection: null,
    closeSettings: mocks.closeSettings, updateSetting: mocks.updateSetting, fetchSettings: mocks.fetchSettings,
  }),
}))
vi.mock('../../stores/useKeyStore', () => ({ useKeyStore: () => ({ hasKey: () => false, setKey: vi.fn(), deleteKey: vi.fn() }) }))
vi.mock('../../stores/useAuthStore', () => ({
  useAuthStore: (selector) => selector({ multiuser: mocks.multiuser, authRequired: mocks.multiuser, providers: [], user: mocks.user }),
}))
vi.mock('../Sidebar/LLMSelector', () => ({ default: () => null }))
vi.mock('../../utils/logger', () => ({ logger: { info: vi.fn(), warn: vi.fn(), error: vi.fn(), debug: vi.fn() } }))
vi.mock('../../utils/diagnostics', () => ({
  collectDiagnostics: mocks.collectDiagnostics,
  diagnosticsToText: (report) => JSON.stringify(report),
}))
vi.mock('../../utils/api', () => ({
  getSemanticScholarKeyStatus: mocks.keyStatus, getGoogleBooksKeyStatus: mocks.keyStatus,
  getSpringerNatureKeyStatus: mocks.keyStatus, getPaperclipKeyStatus: mocks.keyStatus,
  getContactEmail: () => Promise.resolve({ data: { contact_email: '' } }),
  getAuthenticatedSourceSession: () => Promise.resolve({ data: { active: false } }),
  getDatabaseStatus: () => Promise.resolve({ data: { databases: [] } }),
  clearCachedFiles: mocks.clearCachedFiles, autoCreatePath: mocks.autoCreatePath,
}))

import SettingsPanel from './SettingsPanel'

const singleUserSettings = {
  extraction_mode: { value: 'cascade' },
  max_concurrent_checks: { value: '6', min: 1, max: 20 },
  db_path: { value: '' },
  cache_dir: { value: '/srv/cache' },
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.multiuser = false
  mocks.user = { is_admin: true }
  mocks.settings = singleUserSettings
  Object.assign(HTMLDialogElement.prototype, {
    showModal() { this.setAttribute('open', '') },
    close() { this.removeAttribute('open') },
  })
  mocks.collectDiagnostics.mockResolvedValue({ app: 'SourceVerifier' })
  URL.createObjectURL = vi.fn(() => 'blob:report')
  URL.revokeObjectURL = vi.fn()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  delete HTMLDialogElement.prototype.showModal
  delete HTMLDialogElement.prototype.close
})

const open = () => render(<SettingsPanel theme="system" onThemeChange={mocks.onThemeChange = vi.fn()} />)
const rowTitles = () => screen.getAllByRole('heading', { level: 2 }).map(heading => heading.textContent)

describe('Settings page, General', () => {
  it('is a page with the design navigation and General selected', () => {
    open()
    const page = screen.getByRole('main', { name: 'Settings' })
    expect(within(page).getByRole('heading', { level: 1, name: 'Settings' })).toHaveFocus()
    expect(rowTitles()).toContain('Theme')
    expectHeadingOutline()
    const nav = within(screen.getByRole('navigation', { name: 'Settings sections' }))
    expect(nav.getAllByRole('button').map(button => button.textContent)).toEqual(['General', 'Language models', 'API keys', 'Accounts & teams'])
    expect(nav.getByRole('button', { name: 'General' })).toHaveAttribute('aria-current', 'page')
    expect(nav.getByRole('button', { name: 'API keys' })).not.toHaveAttribute('aria-current')
    expect(screen.getByRole('region', { name: 'General' })).toBeInTheDocument()
    expect(screen.getByText('Version 1.2.3')).toBeInTheDocument()
    expect(document.querySelector('.fixed')).toBeNull()
  })

  it('lists the rows of the design in order, then the danger box', () => {
    open()
    expect(rowTitles()).toEqual(['Authenticated sources', 'Theme', 'Reference extraction', 'Concurrent checks',
      'Local reference databases', 'Cache directory', 'Diagnostics', 'Clear cached files'])
    expect(screen.getByText('Light, dark, or the same as your system.')).toBeInTheDocument()
    expect(screen.getByText('How many references are checked at the same time (1 to 20). Until you change it, documents of a batch use 4.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Clear cached files' }).closest('.sv-settings__box--danger')).not.toBeNull()
  })

  it('changes theme, extraction mode and concurrency through the existing handlers', () => {
    open()
    fireEvent.change(screen.getByRole('combobox', { name: 'Theme' }), { target: { value: 'dark' } })
    expect(mocks.onThemeChange).toHaveBeenCalledWith('dark')
    fireEvent.change(screen.getByRole('combobox', { name: 'Reference extraction' }), { target: { value: 'llm-only' } })
    expect(mocks.updateSetting).toHaveBeenCalledWith('extraction_mode', 'llm-only')
    fireEvent.change(screen.getByRole('spinbutton', { name: 'Concurrent checks' }), { target: { value: '8' } })
    expect(mocks.updateSetting).toHaveBeenCalledWith('max_concurrent_checks', '8')
  })

  it.each([
    ['combobox', 'Theme'],
    ['combobox', 'Reference extraction'],
    ['spinbutton', 'Concurrent checks'],
  ])('associates the %s with its visible %s label', (role, name) => {
    open()
    const field = screen.getByRole(role, { name })
    expect(Array.from(field.labels, label => label.textContent)).toEqual([name])
  })

  it('offers Save for a path only after a change and stores it', async () => {
    const fetchMock = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ message: 'Cache directory saved' }) }))
    vi.stubGlobal('fetch', fetchMock)
    open()
    const field = screen.getByRole('textbox', { name: 'Cache directory' })
    expect(field).toHaveValue('/srv/cache')
    expect(screen.queryByRole('button', { name: 'Save the cache directory' })).not.toBeInTheDocument()
    fireEvent.change(field, { target: { value: '/srv/new-cache' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save the cache directory' }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/settings/cache_dir', expect.objectContaining({
      method: 'PUT', body: JSON.stringify({ value: '/srv/new-cache' }),
    })))
    expect(await screen.findByText('Cache directory saved')).toBeInTheDocument()
    expect(mocks.updateSetting).toHaveBeenCalledWith('cache_dir', '/srv/new-cache')
  })

  it('reports a rejected path next to the field', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: false, json: () => Promise.resolve({ detail: 'Directory is not writable' }) })))
    open()
    const field = screen.getByRole('textbox', { name: 'Cache directory' })
    fireEvent.change(field, { target: { value: '/root/nope' } })
    fireEvent.keyDown(field, { key: 'Enter' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Directory is not writable')
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(mocks.updateSetting).not.toHaveBeenCalled()
  })

  it('creates the default folder with "Use default"', async () => {
    mocks.autoCreatePath.mockResolvedValue({ data: { path: '/data/local-databases' } })
    open()
    const row = screen.getByRole('heading', { name: 'Local reference databases' }).closest('.sv-settings__row')
    fireEvent.click(within(row).getByRole('button', { name: 'Use default' }))
    await waitFor(() => expect(mocks.autoCreatePath).toHaveBeenCalledWith('db_path'))
    expect(await within(row).findByText('Default database directory created.')).toBeInTheDocument()
    expect(within(row).getByRole('textbox')).toHaveValue('/data/local-databases')
  })

  it('collects the diagnostic report once for preview and download', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    open()
    const preview = screen.getByRole('button', { name: 'Preview report' })
    expect(preview).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(preview)
    expect(await screen.findByLabelText('Diagnostic report')).toHaveTextContent('{"app":"SourceVerifier"}')
    expect(preview).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: 'Copy JSON' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Open issue with report' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
    expect(mocks.collectDiagnostics).toHaveBeenCalledTimes(1)
    fireEvent.click(preview)
    expect(screen.queryByLabelText('Diagnostic report')).not.toBeInTheDocument()
    click.mockRestore()
  })

  it('downloads the report without opening the preview first', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Download' }))
    await waitFor(() => expect(click).toHaveBeenCalledTimes(1))
    expect(mocks.collectDiagnostics).toHaveBeenCalledTimes(1)
    expect(screen.queryByLabelText('Diagnostic report')).not.toBeInTheDocument()
    click.mockRestore()
  })

  it('clears cached files only after confirmation and says what is deleted', async () => {
    mocks.clearCachedFiles.mockResolvedValue({ data: {} })
    open()
    expect(screen.getByText('Deletes cached AI responses, the reference library and downloaded papers. Your checks, API keys and settings stay.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Clear cached files' }))
    let dialog = within(screen.getByRole('dialog', { name: 'Clear cached files' }))
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.clearCachedFiles).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Clear cached files' }))
    dialog = within(screen.getByRole('dialog', { name: 'Clear cached files' }))
    fireEvent.click(dialog.getByRole('button', { name: 'Clear cached files' }))
    await waitFor(() => expect(mocks.clearCachedFiles).toHaveBeenCalledTimes(1))
    expect(await screen.findByText('Cached files cleared. Run a check again to fill the cache.')).toBeInTheDocument()
  })

  it('shows a failed clear as an alert', async () => {
    mocks.clearCachedFiles.mockRejectedValue({ response: { data: { detail: 'Admin access required' } } })
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Clear cached files' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Clear cached files' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Admin access required')
  })

  it('keeps the single-user rows away from multi-user accounts', () => {
    mocks.multiuser = true
    mocks.user = { is_admin: false }
    open()
    expect(rowTitles()).toEqual(['Theme', 'Reference extraction', 'Diagnostics', 'Clear cached files'])
    expect(screen.queryByRole('textbox', { name: 'Cache directory' })).not.toBeInTheDocument()
    expect(screen.queryByRole('spinbutton', { name: 'Concurrent checks' })).not.toBeInTheDocument()
  })

  it('shows a failed report instead of downloading it', async () => {
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    mocks.collectDiagnostics.mockRejectedValue(new Error('backend unreachable'))
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Download' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The report could not be collected: backend unreachable')
    expect(click).not.toHaveBeenCalled()
    click.mockRestore()
  })

  it('closes with its close button, and Escape in a field leaves the page open', () => {
    open()
    fireEvent.keyDown(screen.getByRole('textbox', { name: 'Cache directory' }), { key: 'Escape' })
    expect(mocks.closeSettings).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Close settings' }))
    expect(mocks.closeSettings).toHaveBeenCalledTimes(1)
  })

  it('closes with Escape, but not while a dialog is open', () => {
    // Settings owns Escape only as the top page, which the router shows at /settings.
    window.history.replaceState(null, '', '/settings')
    onTestFinished(() => window.history.replaceState(null, '', '/'))
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Clear cached files' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(mocks.closeSettings).not.toHaveBeenCalled()
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(mocks.closeSettings).toHaveBeenCalledTimes(1)
  })
})
