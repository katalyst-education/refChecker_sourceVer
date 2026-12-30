import './DetailButton.scss'

/**
 * Carbon v11 button as drawn in the detail frames (detail-spec §0): label
 * 14/18, icon absolutely placed 16px from the right, fixed widths per use.
 * kind: primary | tertiary | danger; size: lg (40) | sm (32).
 */
export default function DetailButton({ kind = 'primary', size = 'sm', icon: Icon = null, width, inset = 16, className = '', style, children, ...rest }) {
  const classes = ['no-hover-fx', 'sv-dbtn', 'sv-dbtn--' + kind, 'sv-dbtn--' + size, Icon ? 'sv-dbtn--icon' : '', inset === 9 ? 'sv-dbtn--compact' : '', className]
  return (
    <button type="button" className={classes.filter(Boolean).join(' ')}
      style={{ inlineSize: width, paddingInlineStart: inset, ...style }} {...rest}>
      <span className="sv-dbtn__label">{children}</span>
      {Icon && <Icon size={16} className="sv-dbtn__icon" />}
    </button>
  )
}
