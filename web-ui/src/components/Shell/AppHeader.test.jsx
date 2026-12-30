import { render, screen, fireEvent } from '@testing-library/react'
import { describe, it, expect, vi } from 'vitest'
import AppHeader from './AppHeader'
import LeftRail from './LeftRail'

// Tabs and rail are hidden below the lg breakpoint by CSS, and jsdom has no
// desktop viewport; visibility per viewport is covered by the production smoke.
const any = { hidden: true }

describe('AppHeader', () => {
  it('marks the active section tab and navigates on click', () => {
    const onNavigate = vi.fn()
    const { container } = render(<AppHeader section="folders" onNavigate={onNavigate} />)
    expect(screen.getByRole('banner')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    expect(container.querySelector('nav[aria-label="SourceVerifier sections"]')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'My folders', ...any }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('button', { name: 'Recent checks', ...any }).getAttribute('aria-current')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Reference library', ...any }))
    expect(onNavigate).toHaveBeenCalledWith('library')
  })

  it('shows statistics only when a handler is provided', () => {
    const { rerender } = render(<AppHeader section="checks" onNavigate={() => {}} />)
    expect(screen.queryByRole('button', { name: 'Statistics' })).toBeNull()
    const onOpenStatistics = vi.fn()
    rerender(<AppHeader section="checks" onNavigate={() => {}} onOpenStatistics={onOpenStatistics} />)
    fireEvent.click(screen.getByRole('button', { name: 'Statistics' }))
    expect(onOpenStatistics).toHaveBeenCalledTimes(1)
  })

  it('marks no section tab on the Settings and Statistics pages', () => {
    const { rerender } = render(<AppHeader section="settings" onNavigate={() => {}} onOpenStatistics={() => {}} />)
    for (const name of ['Recent checks', 'My folders', 'Reference library']) {
      expect(screen.getByRole('button', { name, ...any }).getAttribute('aria-current')).toBeNull()
    }
    expect(screen.getByRole('button', { name: 'Statistics' }).getAttribute('aria-current')).toBeNull()
    rerender(<AppHeader section="statistics" statisticsOpen onNavigate={() => {}} onOpenStatistics={() => {}} />)
    expect(screen.getByRole('button', { name: 'Statistics' }).getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('button', { name: 'Recent checks', ...any }).getAttribute('aria-current')).toBeNull()
  })
})

describe('LeftRail', () => {
  it('opens settings and only offers log out when signed in', () => {
    const onOpenSettings = vi.fn()
    const { rerender } = render(<LeftRail onOpenSettings={onOpenSettings} />)
    fireEvent.click(screen.getByRole('button', { name: 'Settings', ...any }))
    expect(onOpenSettings).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('button', { name: 'Log out', ...any })).toBeNull()
    const onLogout = vi.fn()
    rerender(<LeftRail onOpenSettings={onOpenSettings} onLogout={onLogout} />)
    fireEvent.click(screen.getByRole('button', { name: 'Log out', ...any }))
    expect(onLogout).toHaveBeenCalledTimes(1)
  })

  it('marks Settings while the Settings page is open', () => {
    const { rerender } = render(<LeftRail onOpenSettings={() => {}} />)
    expect(screen.getByRole('button', { name: 'Settings', ...any }).getAttribute('aria-current')).toBeNull()
    rerender(<LeftRail onOpenSettings={() => {}} settingsOpen />)
    expect(screen.getByRole('button', { name: 'Settings', ...any }).getAttribute('aria-current')).toBe('page')
  })
})
