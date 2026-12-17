import { useEffect, useId, useRef, useState } from 'react'
import DetailButton from '../DetailButton'
import { CheckmarkIcon, SearchIcon, UndoIcon } from '../DetailIcons'

const PROMPT_LABEL = 'Keep the reference as cited and mark it as'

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
  const [asking, setAsking] = useState(false)
  const [saving, setSaving] = useState(false)
  const promptId = useId()
  const [focusTarget, setFocusTarget] = useState(null)
  const container = useRef(null)
  // Move focus after the re-render: into the prompt, back to Keep original,
  // or onto Undo decision once the chosen verdict has arrived.
  useEffect(() => {
    if (!focusTarget || busy) return
    const target = container.current?.querySelector('[data-focus="' + focusTarget + '"]')
    if (target) {
      target.focus()
      setFocusTarget(null)
    }
  }, [focusTarget, asking, verdict, busy])

  const ask = () => { setAsking(true); setFocusTarget('verdict') }
  const cancel = () => {
    if (saving) return
    setAsking(false)
    setFocusTarget('keep')
  }
  const choose = async value => {
    if (saving || busy || searching) return
    setSaving(true)
    const saved = await on.keep(value)
    setAsking(false)
    setSaving(false)
    setFocusTarget(saved ? 'undo' : 'keep')
  }
  const undo = async () => {
    if (busy || searching || saving) return
    const undone = await on.undoKeep()
    setFocusTarget(undone ? 'keep' : 'undo')
  }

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
  const escape = event => {
    if (!asking || event.key !== 'Escape') return
    event.preventDefault()
    event.stopPropagation()
    cancel()
  }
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

/** Inline question after Keep original: two verdicts plus Cancel; Escape cancels. */
function VerdictPrompt({ id, blocked, saving, onChoose, onCancel }) {
  const labelId = useId()
  return (
    <div id={id} role="group" aria-labelledby={labelId} className="sv-card__verdict">
      <p id={labelId} className="sv-card__helper">{PROMPT_LABEL}</p>
      <div className="sv-card__actions">
        <DetailButton kind="tertiary" width={86} inset={9} aria-disabled={blocked} onClick={() => onChoose('verified')} data-focus="verdict">Verified</DetailButton>
        <DetailButton kind="tertiary" width={100} inset={9} aria-disabled={blocked} onClick={() => onChoose('unverified')}>Unverified</DetailButton>
        <DetailButton kind="tertiary" width={80} inset={9} aria-disabled={saving} onClick={onCancel}>Cancel</DetailButton>
      </div>
    </div>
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
