import { SHELL_SECTIONS } from '../Shell/shellSections'
import { LogoutIcon, SettingsIcon } from '../Shell/ShellIcons'
import './Sidebar.scss'

/**
 * Mobile navigation drawer (below the lg breakpoint, where the header tabs
 * and the left rail are hidden): the three sections plus Settings and Log out.
 * Recent checks live on the start page, so the old desktop history sidebar
 * is gone; Settings is reached from the rail on desktop only.
 */
export default function Sidebar({ mobileOpen, onMobileClose, onNavigate, onOpenSettings, onLogout, section = 'checks' }) {
  return (
    <>
      {mobileOpen && <div className="sidebar-backdrop" onClick={onMobileClose} aria-hidden="true" />}
      <aside inert={!mobileOpen} className="sidebar-drawer" data-open={mobileOpen || undefined} aria-label="Menu">
        <nav className="sidebar-drawer__nav" aria-label="SourceVerifier sections (menu)">
          {SHELL_SECTIONS.map(({ id, label }) => (
            <button key={id} type="button" className="no-hover-fx sidebar-drawer__item" aria-current={section === id ? 'page' : undefined}
              onClick={() => onNavigate?.(id)}>{label}</button>
          ))}
        </nav>
        <div className="sidebar-drawer__spacer" />
        <div className="sidebar-drawer__footer">
          <button type="button" className="no-hover-fx sidebar-drawer__item" onClick={() => { onMobileClose?.(); onOpenSettings?.() }}>
            <SettingsIcon size={16} />Settings
          </button>
          {onLogout && (
            <button type="button" className="no-hover-fx sidebar-drawer__item" onClick={() => { onMobileClose?.(); onLogout() }}>
              <LogoutIcon size={16} />Log out
            </button>
          )}
        </div>
      </aside>
    </>
  )
}
