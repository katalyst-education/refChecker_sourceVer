import { ChartLineIcon, DocumentIcon } from './ShellIcons'
import { SHELL_SECTIONS } from './shellSections'
import './AppShell.scss'

/**
 * Light Carbon-style header from the Figma shell (47:725): tool mark, section
 * tabs, then databases, statistics, help and account controls on the right.
 * Section tabs collapse into the mobile drawer below the lg breakpoint.
 */
export default function AppHeader({ section, onNavigate, onOpenStatistics, menuButton, databases, children }) {
  return (
    <header className="sv-header">
      {menuButton}
      <div className="sv-header__brand">
        <span className="sv-header__mark" aria-hidden="true"><DocumentIcon size={18} /></span>
        <h1 className="sv-header__name header-title-text">SourceVerifier</h1>
      </div>
      <nav className="sv-header__tabs" aria-label="SourceVerifier sections">
        {SHELL_SECTIONS.map(({ id, label }) => (
          <button key={id} type="button" className="sv-header__tab" aria-current={section === id ? 'page' : undefined}
            onClick={() => onNavigate(id)}>{label}</button>
        ))}
      </nav>
      <div className="sv-header__spacer" />
      {databases && <div className="sv-header__databases">{databases}</div>}
      {onOpenStatistics && (
        <button type="button" className="sv-header__icon-button" onClick={onOpenStatistics}
          aria-label="Statistics" title="Statistics">
          <ChartLineIcon size={18} />
        </button>
      )}
      {children}
    </header>
  )
}
