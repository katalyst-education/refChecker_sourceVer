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
    render(<AppHeader section="folders" onNavigate={onNavigate} />)
    const nav = screen.getByRole('navigation', { name: 'SourceVerifier sections', ...any })
    expect(nav).toBeTruthy()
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
})
