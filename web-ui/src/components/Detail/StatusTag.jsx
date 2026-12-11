import { CheckmarkIcon, HelpIcon, WarningAltIcon } from './DetailIcons'
import { STATUS_LABEL } from './detailModel'

/** Glyph of a status: check (verified, corrected), warning, or help. */
export function StatusIcon({ status, ...props }) {
  if (status === 'verified' || status === 'corrected') return <CheckmarkIcon {...props} />
  if (status === 'warning' || status === 'error') return <WarningAltIcon {...props} />
  return <HelpIcon {...props} />
}

/** Tag pill of the card head (§7, §8): h24, radius 12, icon 13, label 12/16. */
export default function StatusTag({ status }) {
  return (
    <span className={'sv-tag sv-tag--' + status}>
      <StatusIcon status={status} size={13} />
      {STATUS_LABEL[status]}
    </span>
  )
}
