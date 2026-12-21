import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi, beforeEach } from 'vitest'

// R46: the Email-support control must route the mailto: through the OS handler
// (openExternal in the desktop shell, window.location on web) — NOT a bare
// <a href="mailto:"> which renders a blank page in the webview / a blank tab.

const openExternal = vi.fn()
let tauriFlag = true
vi.mock('../../utils/tauriBridge', () => ({
  isTauri: () => tauriFlag,
  openExternal: (...args) => openExternal(...args),
}))

import HelpPage from './HelpPage'
import { useSettingsStore } from '../../stores/useSettingsStore'

function renderHelp() {
  render(<HelpPage mainId="main" returnPath="/" />)
}

describe('HelpPage — email support (R46)', () => {
  beforeEach(() => {
    openExternal.mockClear()
    tauriFlag = true
  })

  it('renders Email support as a button, not a bare mailto anchor', () => {
    renderHelp()
    const email = screen.getByText('Email support')
    expect(email.closest('a')).toBeNull()
    expect(email.closest('button')).not.toBeNull()
  })

  it('routes the mailto through openExternal in the desktop shell, with both recipients', () => {
    tauriFlag = true
    renderHelp()
    fireEvent.click(screen.getByText('Email support'))
    expect(openExternal).toHaveBeenCalledTimes(1)
    const url = openExternal.mock.calls[0][0]
    expect(url).toMatch(/^mailto:/)
    expect(url).toContain('cc=') // second recipient preserved as Cc
    expect(url).toContain('subject=')
  })

  it('on web, navigates the current tab to the mailto URL (no openExternal, no new tab)', () => {
    tauriFlag = false
    const orig = window.location
    const setHref = vi.fn()
    delete window.location
    window.location = { ...orig, set href(v) { setHref(v) } }
    renderHelp()
    fireEvent.click(screen.getByText('Email support'))
    expect(openExternal).not.toHaveBeenCalled()
    expect(setHref).toHaveBeenCalledTimes(1)
    expect(setHref.mock.calls[0][0]).toMatch(/^mailto:/)
    window.location = orig
  })
})

describe('HelpPage — first steps and keyboard', () => {
  it('deep-links first steps into the matching settings section', () => {
    const openSettings = vi.fn()
    useSettingsStore.setState({ openSettings })
    renderHelp()
    fireEvent.click(screen.getByText('Add a Semantic Scholar key'))
    expect(openSettings).toHaveBeenCalledWith('API Keys')
  })

  it('focuses its visible primary heading', () => {
    renderHelp()
    expect(screen.getByRole('heading', { name: 'Help', level: 1 })).toHaveFocus()
  })
})
