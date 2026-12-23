import { ChartLineIcon, DocumentIcon } from './ShellIcons'
import { SHELL_SECTIONS } from './shellSections'
import './AppShell.scss'

/**
 * Light Carbon-style header from the Figma shell (47:725): tool mark, section
 * tabs, then databases, statistics, help and account controls on the right.
 * Section tabs collapse into the mobile drawer below the lg breakpoint.
 * On the Settings and Statistics pages no tab is current (`section` is then
 * not one of the tab ids); the Statistics button marks its own page.
 */
export default function AppHeader({ section, onNavigate, onOpenStatistics, statisticsOpen = false, menuButton, databases, children }) {
  return (
    <header className="sv-header">
      {menuButton}
      <div className="sv-header__brand">
        <span className="sv-header__mark" aria-hidden="true"><DocumentIcon size={18} /></span>
        <span className="sv-header__name header-title-text">SourceVerifier</span>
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
          aria-label="Statistics" title="Statistics" aria-current={statisticsOpen ? 'page' : undefined}>
          <ChartLineIcon size={18} />
        </button>
      )}
      {children}
    </header>
  )
}
