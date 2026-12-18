import DetailButton from '../DetailButton'
import { CheckmarkIcon, SearchIcon, UndoIcon } from '../DetailIcons'
import VerdictPrompt from './VerdictPrompt'
import useVerdictQuestion from './useVerdictQuestion'

/**
 * Apply / Keep original / Deep search (warning, error), Deep search + Keep
 * original (unverified) or Undo correction (corrected) — §7, §8.
 * Keep original asks for the user's verdict (verified / unverified); a row
 * carrying that verdict offers Undo decision instead.
 */
export default function CardActions({ row, canApply, verifiedAuthors, pending, searching, error, on }) {
  const { status } = row
  const busy = !!pending
  const verdict = row.ref?.user_verdict?.status
  const { asking, saving, promptId, container, ask, cancel, choose, undo, onKeyDown: escape } = useVerdictQuestion({
    verdict, busy, blocked: busy || searching, onKeep: value => on.keep(value), onUndo: () => on.undoKeep(),
  })

  if (verdict === 'verified' || verdict === 'unverified') {
    return (
      <Actions containerRef={container} error={error} note={'You kept the reference as cited and marked it ' + verdict + '.'}>
        {verdict === 'unverified' && (
          <DetailButton kind="primary" icon={SearchIcon} width={127} inset={9} disabled={searching || busy || saving} onClick={on.deepSearch}>Deep search</DetailButton>
        )}
        <DetailButton kind="tertiary" icon={UndoIcon} width={140} inset={9} aria-disabled={busy || searching || saving} onClick={undo}
          data-focus="undo">{busy ? 'Undoing…' : 'Undo decision'}</DetailButton>
      </Actions>
    )
  }
  if (status === 'corrected') {
    return (
      <Actions error={error}>
        <DetailButton kind="tertiary" icon={UndoIcon} width={150} inset={9} disabled={busy} onClick={on.undoCorrection}>
          {busy ? 'Undoing…' : 'Undo correction'}
        </DetailButton>
      </Actions>
    )
  }
  if (status === 'not-checked') return null
  const keep = (
    <DetailButton kind="tertiary" width={104} inset={9} disabled={busy || searching || saving} onClick={asking ? cancel : ask}
      aria-expanded={asking} aria-controls={asking ? promptId : undefined} data-focus="keep">Keep original</DetailButton>
  )
  const prompt = asking && <VerdictPrompt id={promptId} blocked={saving || busy || searching} saving={saving} onChoose={choose} onCancel={cancel} />
  const note = saving && 'Saving decision…'
  if (status === 'unverified') {
    return (
      <Actions containerRef={container} onKeyDown={escape} error={error} note={note} after={prompt}>
        <DetailButton kind="primary" icon={SearchIcon} width={127} inset={9} disabled={searching || busy || asking} onClick={on.deepSearch}>Deep search</DetailButton>
        {keep}
      </Actions>
    )
  }
  if (status !== 'warning' && status !== 'error' && !canApply) return null
  return (
    <Actions containerRef={container} onKeyDown={escape} error={error} note={note} after={prompt}>
      {!canApply && verifiedAuthors?.length ? (
        <DetailButton kind="primary" icon={CheckmarkIcon} width={170} inset={9} disabled={busy || searching || asking}
          title={'Replace the cited authors with the verified list: ' + verifiedAuthors.join('; ')}
          onClick={on.takeVerifiedAuthors}>Use verified authors</DetailButton>
      ) : (
        <DetailButton kind="primary" icon={CheckmarkIcon} width={86} inset={9} disabled={!canApply || busy || asking}
          title={canApply ? 'Use the published record for this reference' : 'No correction is available for this reference'}
          onClick={on.apply}>{busy && !saving ? 'Applying…' : 'Apply'}</DetailButton>
      )}
      {keep}
      {(status === 'warning' || status === 'error') && (
        <DetailButton kind="tertiary" icon={SearchIcon} width={131} inset={9} disabled={searching || busy || asking} onClick={on.deepSearch}>Deep search</DetailButton>
      )}
    </Actions>
  )
}

function Actions({ containerRef, onKeyDown, error, note, after, children }) {
  return (
    <div ref={containerRef} onKeyDown={onKeyDown}>
      <div className="sv-card__actions">{children}</div>
      {after}
      {note && <p className="sv-card__helper" role="status">{note}</p>}
      {error && <p role="alert" className="sv-card__error">{error}</p>}
    </div>
  )
}
