/**
 * Fixed-square icon button (BUTTON_DESIGN §1.4). A 28×28 box by default, or
 * 22×22 when size="sm", with the token radius (8px) and a ghost fill. It centers
 * a single 14px (--control-icon) glyph in the fixed-size control.
 *
 * Carries .rc-control for the :focus-visible ring.
 */
export default function IconButton({
  children,
  size = 'md',
  disabled = false,
  className = '',
  style: styleProp = {},
  ...props
}) {
  const cls = [
    'rc-iconbtn',
    'rc-control',
    size === 'sm' ? 'rc-iconbtn-sm' : '',
    className,
  ].filter(Boolean).join(' ')

  return (
    <button
      type="button"
      className={cls}
      disabled={disabled}
      style={styleProp}
      {...props}
    >
      {children}
    </button>
  )
}
