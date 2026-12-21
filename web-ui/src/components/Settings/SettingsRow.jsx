/**
 * One row of a settings box (Figma 153:10932 ff.): title and hint on the left,
 * the control in a 300px column on the right, optional details below.
 */
export default function SettingsRow({ title, hint, detail, control, controlId, danger = false, children }) {
  const below = Array.isArray(children) ? children.some(Boolean) : !!children
  return (
    <div className={'sv-settings__row' + (danger ? ' sv-settings__row--danger' : '')}>
      <div className="sv-settings__row-main">
        <div className="sv-settings__text">
          <h2 className="sv-settings__row-title">
            {controlId ? <label htmlFor={controlId}>{title}</label> : title}
          </h2>
          {hint && <p className="sv-settings__hint">{hint}</p>}
          {detail && <p className="sv-settings__hint">{detail}</p>}
        </div>
        {control && <div className="sv-settings__control">{control}</div>}
      </div>
      {below && <div className="sv-settings__below">{children}</div>}
    </div>
  )
}
