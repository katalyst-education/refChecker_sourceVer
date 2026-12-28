import DetailButton from './DetailButton'
import { ArrowLeftIcon, CloseIcon, RenewIcon, ShareIcon } from './DetailIcons'
import { metaParts } from './detailModel'

/** "36 references: 33 verified, 1 corrected, 2 warnings · 1 removed" (§1, §12). */
function MetaLine({ total, counts, removed, cancelled }) {
  const parts = metaParts(counts)
  const checked = total - (counts['not-checked'] || 0)
  return (
    <p className="sv-title__meta">
      {cancelled && <strong>{'Cancelled — ' + checked + ' of ' + total + ' checked'}</strong>}
      {cancelled && ' · '}
      {total + (total === 1 ? ' reference' : ' references') + (parts.length ? ': ' : '')}
      {parts.map(([status, n, word], i) => (
        <span key={status}>{i > 0 && ', '}<strong className={'sv-meta--' + status}>{n + ' ' + word}</strong></span>
      ))}
      {removed > 0 && ' · ' + removed + ' removed'}
      {total > 0 && <span className="block">Counts entries in this check’s reference list, not in-text citations or distinct works.</span>}
    </p>
  )
}

/**
 * Spinner + "Checking reference 22 of 36 · …" + progress bar (§16).
 * `provisional` references had a source that did not answer; the check goes
 * through them again once every reference has a result.
 */
function ProgressLine({ processed, total, counts, phase, provisional = 0 }) {
  const again = provisional > 0 ? provisional + (provisional === 1 ? ' reference' : ' references') : ''
  const current = Math.min(processed + 1, total)
  const sofar = [counts.verified + ' verified', counts.warning && counts.warning + (counts.warning === 1 ? ' warning' : ' warnings'),
    counts.error && counts.error + (counts.error === 1 ? ' error' : ' errors')].filter(Boolean).join(', ')
  const percent = total > 0 ? Math.min(100, (processed / total) * 100) : 0
  return (
    <div className="sv-title__progress">
      <p className="sv-title__progress-line" role="status">
        <span className="sv-dspinner" aria-hidden="true" />
        <span>{total <= 0 ? phase || 'Starting the check…'
          : again && processed >= total ? <>Checking <strong>{again}</strong>{' again, a source did not answer · ' + sofar + ' so far'}</>
            : <>Checking reference <strong>{current + ' of ' + total}</strong>{' · ' + sofar + ' so far' + (again ? ' · ' + again + ' will be checked again' : '')}</>}</span>
      </p>
      <div className="sv-title__bar" role="progressbar" aria-label="Check progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)}>
        <span style={{ inlineSize: percent + '%' }} />
      </div>
    </div>
  )
}

/**
 * Title bar of the check (§1, §16): back link, file name (the page title), meta
 * or progress line, tabs, and Re-check / Cancel check / Share results.
 */
export default function TitleBar({ fileName, onBack, total, counts, removed, cancelled = false, inProgress, progress, tabs,
  cancelledBeforeExtraction, cancelledWithoutResults, recheck, onCancelCheck, canCancel, onShare, canShare, more, attachments }) {
  return (
    <header className={'sv-title' + (inProgress ? ' sv-title--progress' : '')}>
      <div className="sv-title__main">
        <button type="button" className="no-hover-fx sv-title__back" onClick={onBack}>
          <ArrowLeftIcon size={14} /> Recent checks
        </button>
        <h1 className="sv-title__name">{fileName}</h1>
        {inProgress ? (
          <ProgressLine processed={progress.processed} total={progress.total} counts={counts} phase={progress.phase} provisional={progress.provisional} />
        ) : cancelledBeforeExtraction ? (
          <p className="sv-title__meta"><strong>Cancelled before extraction</strong></p>
        ) : cancelledWithoutResults ? (
          <p className="sv-title__meta"><strong>Cancelled — no reference results saved</strong></p>
        ) : (
          <MetaLine total={total} counts={counts} removed={removed} cancelled={cancelled} />
        )}
        {tabs}
      </div>
      <div className="sv-title__actions">
        {attachments}
        {inProgress ? (
          <DetailButton kind="tertiary" size="lg" icon={CloseIcon} width={159} disabled={!canCancel} onClick={onCancelCheck}>Cancel check</DetailButton>
        ) : recheck && (
          <DetailButton kind="tertiary" size="lg" icon={RenewIcon} width={273} disabled={recheck.disabled} onClick={recheck.onClick}
            title="Read the document once more and re-check the error and unverified references. References not checked yet get their first check.">{recheck.label}</DetailButton>
        )}
        <DetailButton kind="primary" size="lg" icon={ShareIcon} width={165} disabled={!canShare} onClick={onShare}>Share results</DetailButton>
        {more}
      </div>
    </header>
  )
}
