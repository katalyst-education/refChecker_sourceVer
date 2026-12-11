import { useState, useRef, useEffect } from 'react'
import { isTauri, openExternal } from '../../utils/tauriBridge'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useConfigStore } from '../../stores/useConfigStore'
import { AddIcon, CheckmarkIcon, DownloadIcon, EmailIcon, HelpIcon, LaunchIcon } from '../Shell/ShellIcons'
import '../Shell/AppShell.scss'

// Issues go to the upstream project (Mark Russinovich's repo), not this fork.
const UPSTREAM_GITHUB_URL = 'https://github.com/markrussinovich/refchecker'
const ISSUES_URL = `${UPSTREAM_GITHUB_URL}/issues/new`
const SUPPORT_EMAILS = ['ariorad.moniri@live.acibadem.edu.tr', 'mark.russinovich@microsoft.com']
// Basic, reliable mailto: primary recipient + cc so every client parses it (some
// choke on a bare comma-joined recipient list). Rendered as a real <a href> so
// the OS / global link handler opens the mail client — a JS handler can no-op.
const [SUPPORT_TO, ...SUPPORT_CC] = SUPPORT_EMAILS
const MAILTO_URL = `mailto:${SUPPORT_TO}?cc=${encodeURIComponent(SUPPORT_CC.join(','))}&subject=${encodeURIComponent('SourceVerifier support')}`

function HelpItem({ icon: Icon, title, detail, onClick, done }) {
  return (
    <button type="button" className="sv-help__item" onClick={onClick}>
      <Icon size={16} className={done ? 'sv-help__icon sv-help__icon--done' : 'sv-help__icon'} />
      <span className="sv-help__text">
        <span className="sv-help__title">{title}</span>
        {detail && <span className="sv-help__detail">{detail}</span>}
      </span>
    </button>
  )
}

/**
 * Help & support popover in the header (Figma 151:10098): first steps deep-link
 * into Settings; support items open a GitHub issue or email the maintainers.
 * External links go through openExternal in the Tauri desktop shell (mailto included).
 */
export default function SupportMenu() {
  const [open, setOpen] = useState(false)
  const ref = useRef(null)
  const triggerRef = useRef(null)
  const openSettings = useSettingsStore((s) => s.openSettings)
  const hasLlm = useConfigStore((s) => (s.configs?.length ?? 0) > 0)

  useEffect(() => {
    if (!open) return undefined
    const onDown = (e) => { if (ref.current && !ref.current.contains(e.target)) setOpen(false) }
    const onKey = (e) => { if (e.key === 'Escape') { setOpen(false); triggerRef.current?.focus() } }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => { document.removeEventListener('mousedown', onDown); document.removeEventListener('keydown', onKey) }
  }, [open])

  const settings = (section) => { setOpen(false); openSettings(section) }

  // GitHub issue: desktop hands off to the OS default browser via the shell
  // plugin; in the browser dev build we open a new tab.
  const openUrl = (url) => {
    setOpen(false)
    if (isTauri()) { openExternal(url); return }
    window.open(url, '_blank', 'noopener,noreferrer')
  }

  // Email: hand the mailto: URL to the OS mail handler. In the desktop shell go
  // through openExternal (the webview itself can't navigate to mailto: — it just
  // renders a blank page); on web, set the CURRENT tab's location to the mailto:
  // URL (a new tab / window.open on a mailto target also renders blank).
  const emailSupport = () => {
    setOpen(false)
    if (isTauri()) { openExternal(MAILTO_URL); return }
    window.location.href = MAILTO_URL
  }

  return (
    <div className="sv-help" ref={ref}>
      <button type="button" ref={triggerRef} onClick={() => setOpen((o) => !o)}
        className="sv-header__icon-button" aria-label="Help & support" title="Help & support"
        aria-expanded={open} aria-haspopup="true">
        <HelpIcon size={18} />
      </button>
      {open && (
        <div className="sv-help__panel" role="group" aria-label="Help & support">
          <div className="sv-help__heading">Help &amp; support</div>
          <div className="sv-help__section">First steps</div>
          <HelpItem icon={hasLlm ? CheckmarkIcon : AddIcon} done={hasLlm} title="Add a language model key"
            detail={hasLlm ? 'Configured' : 'Needed to extract references from documents.'} onClick={() => settings('LLM')} />
          <HelpItem icon={DownloadIcon} title="Download the offline database pack"
            detail="Optional. Makes checks faster and works without internet." onClick={() => settings('General')} />
          <HelpItem icon={AddIcon} title="Add a Semantic Scholar key" detail="Optional. Raises the rate limit." onClick={() => settings('API Keys')} />
          <div className="sv-help__divider" role="separator" />
          <HelpItem icon={LaunchIcon} title="Open a GitHub issue" onClick={() => openUrl(ISSUES_URL)} />
          <HelpItem icon={LaunchIcon} title="SourceVerifier on GitHub" onClick={() => openUrl(UPSTREAM_GITHUB_URL)} />
          <HelpItem icon={EmailIcon} title="Email support" onClick={emailSupport} />
        </div>
      )}
    </div>
  )
}
