import './Pages.scss'

/** Dashed empty-state panel of a section page: round icon, title, one sentence and an optional action. */
export default function EmptyPanel({ icon, title, children, action }) {
  return (
    <div className="sv-empty-panel">
      <span className="sv-empty-panel__icon" aria-hidden="true">{icon}</span>
      <h3 className="sv-empty-panel__title">{title}</h3>
      <p className="sv-empty-panel__text">{children}</p>
      {action && <div className="sv-empty-panel__action">{action}</div>}
    </div>
  )
}
