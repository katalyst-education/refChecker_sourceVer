import { useId, useState } from 'react'
import { copyToClipboard } from '../../../utils/formatters'
import { CheckmarkIcon, CopyIcon } from '../DetailIcons'
import { blockDiff, citedText, suggestedText } from '../detailModel'
import Toggle from './Toggle'

/** "Show complete suggestion" (or reference) + grey citation box with copy (§7). */
export default function SuggestionBox({ row, format }) {
  const [open, setOpen] = useState(false)
  const [copied, setCopied] = useState(false)
  const id = useId()
  const corrected = row.status === 'corrected'
  const cited = citedText(row.ref, format, row.position)
  const full = corrected ? cited : suggestedText(row.ref, format, row.position)
  if (!full) return null
  const ops = corrected || full === cited ? null : blockDiff(cited, full)
  const copy = async () => {
    await copyToClipboard(full)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }
  const what = corrected ? 'reference' : 'suggestion'
  return (
    <div className="sv-card__suggestion">
      <Toggle open={open} onToggle={() => setOpen(value => !value)} controls={id} small
        show={'Show complete ' + what} hide={'Hide complete ' + what} />
      {open && (
        <div id={id} className="sv-cite-box">
          <p>{ops ? ops.map((op, i) => op.type === 'del'
            ? <del key={i} className="sv-del">{op.word + op.sep}</del>
            : <span key={i}>{op.word + op.sep}</span>) : full}</p>
          <button type="button" className="no-hover-fx sv-card__icon-btn" onClick={copy}
            aria-label={copied ? 'Copied' : 'Copy complete ' + what}>
            {copied ? <CheckmarkIcon size={15} /> : <CopyIcon size={15} />}
          </button>
        </div>
      )}
    </div>
  )
}
