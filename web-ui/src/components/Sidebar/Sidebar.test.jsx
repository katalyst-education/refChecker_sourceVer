import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import Sidebar from './Sidebar'

describe('mobile navigation drawer', () => {
  it('carries the sections, Settings and Log out, and is inert while closed', () => {
    const props = { onMobileClose: vi.fn(), onNavigate: vi.fn(), onOpenSettings: vi.fn(), onLogout: vi.fn() }
    const { container, rerender } = render(<Sidebar mobileOpen={false} section="folders" {...props} />)
    expect(container.querySelector('.sidebar-drawer')).toHaveAttribute('inert')
    rerender(<Sidebar mobileOpen section="folders" {...props} />)
    const nav = screen.getByRole('navigation', { name: 'SourceVerifier sections (menu)' })
    expect(nav).toHaveTextContent('Recent checksMy foldersReference library')
    expect(screen.getByRole('button', { name: 'My folders' })).toHaveAttribute('aria-current', 'page')
    fireEvent.click(screen.getByRole('button', { name: 'Recent checks' }))
    expect(props.onNavigate).toHaveBeenCalledWith('checks')
    fireEvent.click(screen.getByRole('button', { name: 'Settings' }))
    expect(props.onOpenSettings).toHaveBeenCalled()
    expect(props.onMobileClose).toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Log out' }))
    expect(props.onLogout).toHaveBeenCalled()
    // No history list any more: Recent checks live on the start page.
    expect(screen.queryByText('History')).toBeNull()
  })
})
