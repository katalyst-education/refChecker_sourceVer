import { LogoutIcon, SettingsIcon } from './ShellIcons'
import './AppShell.scss'

/**
 * Standalone-only left rail (Figma 55:3344): org mark on top, Settings and
 * Log out at the bottom. Log out only appears when a user is signed in.
 */
export default function LeftRail({ onOpenSettings, onLogout, settingsOpen = false }) {
  return (
    <nav className="sv-rail" aria-label="Application">
      <span className="sv-rail__mark" aria-hidden="true">K</span>
      <div className="sv-rail__spacer" />
      <button type="button" className="sv-rail__button" onClick={onOpenSettings} aria-label="Settings" title="Settings"
        aria-current={settingsOpen ? 'page' : undefined}>
        <SettingsIcon size={20} />
      </button>
      {onLogout && (
        <button type="button" className="sv-rail__button" onClick={onLogout} aria-label="Log out" title="Log out">
          <LogoutIcon size={18} />
        </button>
      )}
    </nav>
  )
}
