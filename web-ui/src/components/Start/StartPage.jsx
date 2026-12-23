import RecentChecks from './RecentChecks'
import './StartPage.scss'

/**
 * Start page (Figma 47:699): page title, optional onboarding, the input card
 * and the Recent-checks list in a centred 1116px column.
 */
export default function StartPage({ onboarding, input, onOpenCheck }) {
  return (
    <div className="sv-start">
      <div className="sv-start__column">
        <h1 className="sv-start__title">Check a document</h1>
        {onboarding}
        {input}
        <RecentChecks onOpenCheck={onOpenCheck} />
      </div>
    </div>
  )
}
