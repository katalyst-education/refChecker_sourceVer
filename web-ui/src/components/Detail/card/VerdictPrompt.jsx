import { useId } from 'react'
import DetailButton from '../DetailButton'

const PROMPT_LABEL = 'Keep the reference as cited and mark it as'

/**
 * Inline question after Keep original: two verdicts plus Cancel; Escape
 * cancels (useVerdictQuestion). `Button` lets a host keep its own button style.
 */
export default function VerdictPrompt({ id, blocked, saving, onChoose, onCancel, Button = DetailButton, className = 'sv-card__verdict' }) {
  const labelId = useId()
  return (
    <div id={id} role="group" aria-labelledby={labelId} className={className}>
      <p id={labelId} className="sv-card__helper">{PROMPT_LABEL}</p>
      <div className="sv-card__actions">
        <Button kind="tertiary" width={86} inset={9} aria-disabled={blocked} onClick={() => onChoose('verified')} data-focus="verdict">Verified</Button>
        <Button kind="tertiary" width={100} inset={9} aria-disabled={blocked} onClick={() => onChoose('unverified')}>Unverified</Button>
        <Button kind="tertiary" width={80} inset={9} aria-disabled={saving} onClick={onCancel}>Cancel</Button>
      </div>
    </div>
  )
}
