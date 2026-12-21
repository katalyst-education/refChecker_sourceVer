import { useRef, useEffect } from 'react'
import { isTauri, openExternal } from '../../utils/tauriBridge'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useConfigStore } from '../../stores/useConfigStore'
import { AddIcon, CheckmarkIcon, DownloadIcon, EmailIcon, LaunchIcon } from '../Shell/ShellIcons'
import { batchIdFromPath, checkIdFromPath } from '../../utils/checkRoute'
import RecentChecksLink from '../common/RecentChecksLink'
import '../Shell/AppShell.scss'
import './Pages.scss'

// Issues go to the upstream project (Mark Russinovich's repo), not this fork.
const UPSTREAM_GITHUB_URL = 'https://github.com/markrussinovich/refchecker'
const ISSUES_URL = `${UPSTREAM_GITHUB_URL}/issues/new`
const SUPPORT_EMAILS = ['ariorad.moniri@live.acibadem.edu.tr', 'mark.russinovich@microsoft.com']
// Basic, reliable mailto: primary recipient + cc so every client parses it (some
// choke on a bare comma-joined recipient list). Rendered as a real <a href> so
// the OS / global link handler opens the mail client — a JS handler can no-op.
const [SUPPORT_TO, ...SUPPORT_CC] = SUPPORT_EMAILS
const MAILTO_URL = `mailto:${SUPPORT_TO}?cc=${encodeURIComponent(SUPPORT_CC.join(','))}&subject=${encodeURIComponent('SourceVerifier support')}`

function HelpItem({ icon: Icon, title, detail, onClick, done, link }) {
  return (
    <button type="button" className="sv-help__item" onClick={onClick}>
      <Icon size={16} className={`sv-help__icon${done ? ' sv-help__icon--done' : ''}${link ? ' sv-help__icon--link' : ''}`} />
      <span className="sv-help__text">
        <span className="sv-help__title">{title}</span>
        {detail && <span className="sv-help__detail">{detail}</span>}
      </span>
    </button>
  )
}

/** Keep the return destination from this browser entry, not from an unrelated tab's history. */
export default function HelpPage({ mainId, returnPath, onBack }) {
  const heading = useRef(null)
  const openSettings = useSettingsStore((s) => s.openSettings)
  const hasLlm = useConfigStore((s) => (s.configs?.length ?? 0) > 0)

  useEffect(() => { heading.current?.focus() }, [])

  const openIssue = () => {
    if (isTauri()) { openExternal(ISSUES_URL); return }
    window.open(ISSUES_URL, '_blank', 'noopener,noreferrer')
  }

  // Desktop hands off to the OS; the web must not open a blank mailto tab.
  const emailSupport = () => {
    if (isTauri()) { openExternal(MAILTO_URL); return }
    window.location.href = MAILTO_URL
  }

  const returnLabel = checkIdFromPath(returnPath) !== null ? 'Back to check'
    : batchIdFromPath(returnPath) !== null ? 'Back to batch' : 'Back to previous view'

  return (
    <main id={mainId} className="sv-page" aria-labelledby="help-heading">
      <div className="sv-page__column">
        <div className="sv-page__heading">
          <h1 id="help-heading" className="sv-page__title" tabIndex={-1} ref={heading}>Help</h1>
          <p className="sv-page__lead">Set up SourceVerifier or get support.</p>
          <div>
            {returnPath === '/' ? <RecentChecksLink onBack={onBack} /> : (
              <button type="button" className="no-hover-fx sv-link" onClick={onBack}>{returnLabel}</button>
            )}
          </div>
        </div>
        <div className="sv-help__actions">
          <h2 className="sv-help__section">First steps</h2>
          <HelpItem icon={hasLlm ? CheckmarkIcon : AddIcon} done={hasLlm} title="Add a language model key"
            detail={hasLlm ? 'Configured' : 'Needed to extract references from documents.'} onClick={() => openSettings('LLM')} />
          <HelpItem icon={DownloadIcon} title="Download the offline database pack"
            detail="Optional. Makes checks faster and works without internet." onClick={() => openSettings('General')} />
          <HelpItem icon={AddIcon} title="Add a Semantic Scholar key" detail="Optional. Raises the rate limit." onClick={() => openSettings('API Keys')} />
          <h2 className="sv-help__section">Contact support</h2>
          <HelpItem link icon={LaunchIcon} title="Open a GitHub issue" onClick={openIssue} />
          <HelpItem link icon={EmailIcon} title="Email support" onClick={emailSupport} />
        </div>
      </div>
    </main>
  )
}
