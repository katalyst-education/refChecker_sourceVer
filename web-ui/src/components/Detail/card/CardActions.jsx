import DetailButton from '../DetailButton'
import { CheckmarkIcon, SearchIcon, UndoIcon } from '../DetailIcons'

/**
 * Apply / Keep original / Deep search (warning, error), Deep search + Keep
 * original (unverified) or Undo correction (corrected) — §7, §8.
 */
export default function CardActions({ row, canApply, verifiedAuthors, decision, pending, searching, error, on }) {
  const { status } = row
  const busy = !!pending
  if (status === 'corrected') {
    return (
      <Actions error={error}>
        <DetailButton kind="tertiary" icon={UndoIcon} width={150} inset={9} disabled={busy} onClick={on.undoCorrection}>
          {busy ? 'Undoing…' : 'Undo correction'}
        </DetailButton>
      </Actions>
    )
  }
  const kept = decision?.status === 'rejected'
  const keep = (
    <DetailButton kind="tertiary" width={104} inset={9} disabled={busy || kept} onClick={on.keep}
      aria-pressed={kept}>{kept ? 'Kept' : 'Keep original'}</DetailButton>
  )
  if (status === 'unverified') {
    return (
      <Actions error={error} note={kept && 'You kept the reference as cited.'}>
        <DetailButton kind="primary" icon={SearchIcon} width={127} inset={9} disabled={searching} onClick={on.deepSearch}>Deep search</DetailButton>
        {keep}
      </Actions>
    )
  }
  if (status !== 'warning' && status !== 'error' && !canApply) return null
  return (
    <Actions error={error} note={kept && 'You kept the reference as cited.'}>
      {!canApply && verifiedAuthors?.length ? (
        <DetailButton kind="primary" icon={CheckmarkIcon} width={170} inset={9} disabled={busy || searching}
          title={'Replace the cited authors with the verified list: ' + verifiedAuthors.join('; ')}
          onClick={on.takeVerifiedAuthors}>Use verified authors</DetailButton>
      ) : (
        <DetailButton kind="primary" icon={CheckmarkIcon} width={86} inset={9} disabled={!canApply || busy}
          title={canApply ? 'Use the published record for this reference' : 'No correction is available for this reference'}
          onClick={on.apply}>{busy ? 'Applying…' : 'Apply'}</DetailButton>
      )}
      {keep}
      {(status === 'warning' || status === 'error') && (
        <DetailButton kind="tertiary" icon={SearchIcon} width={131} inset={9} disabled={searching} onClick={on.deepSearch}>Deep search</DetailButton>
      )}
    </Actions>
  )
}

function Actions({ error, note, children }) {
  return (
    <>
      <div className="sv-card__actions">{children}</div>
      {note && <p className="sv-card__helper">{note}</p>}
      {error && <p role="alert" className="sv-card__error">{error}</p>}
    </>
  )
}
