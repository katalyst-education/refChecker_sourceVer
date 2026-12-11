import RecentChecks from './RecentChecks'
import './StartPage.scss'

/**
 * Start page (Figma 47:699): page title, optional onboarding, the input card
 * and the Recent-checks list in a centred 1116px column.
 *
 * The page title is an h2: the header's "SourceVerifier" is the one h1 of
 * every view, so the start page must not add a second one.
 */
export default function StartPage({ onboarding, input, onOpenCheck }) {
  return (
    <div className="sv-start">
      <div className="sv-start__column">
        <h2 className="sv-start__title">Check a document</h2>
        {onboarding}
        {input}
        <RecentChecks onOpenCheck={onOpenCheck} />
      </div>
    </div>
  )
}
