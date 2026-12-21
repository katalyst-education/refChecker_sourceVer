import Button from '../common/Button'
import useReferenceReextraction from '../../hooks/useReferenceReextraction'

export default function ReferenceReextractionButton({ checkId, references, disabled = false, children }) {
  // The action is disabled for as long as the check is unfinished.
  const state = useReferenceReextraction({ checkId, references, finished: !disabled })
  const { count, active, operation, starting, recovering, recoveryError, start, cancel } = state
  if (!checkId || checkId < 1) return null
  const controls = (
    <div className="flex flex-wrap items-center gap-2">
      <Button type="button" variant="outline" size="pill" onClick={start}
        disabled={disabled || starting || active || recovering || !!recoveryError || count === 0}
        title="Read the document once and re-extract error and unverified references. Changed citation data triggers a search across all databases; unchanged entries retain their current results. References not checked yet get their first check.">
        {starting || active ? 'Re-checking open references…' : `Re-check open references (${count})`}
      </Button>
      {active && <Button type="button" variant="ghost" size="pill" onClick={cancel} disabled={operation.status === 'cancelling'}>
        {operation.status === 'cancelling' ? 'Cancelling…' : 'Cancel'}
      </Button>}
    </div>
  )
  const feedback = <ReextractionFeedback state={state} />
  return children ? children({ controls, feedback }) : <div className="space-y-2">{controls}{feedback}</div>
}

export function ReextractionFeedback({ state }) {
  const { recovering, active, operation, progress, error, recoveryError, failures, previousRuns, retry } = state
  const showStatus = recovering || active || operation?.status
  return (showStatus || error || recoveryError || failures.length > 0 || previousRuns.length > 0) ? (
    <section aria-label="Reference re-extraction results" className="space-y-2 break-words text-xs"
      style={{ color: 'var(--color-text-secondary)' }}>
      {showStatus && <p role="status" aria-live="polite">
        {operation?.error_message || progress.message || (recovering ? 'Restoring re-extraction status…' : 'Waiting to re-extract references…')}
        {active && progress.total > 0 ? ` (${progress.completed || 0}/${progress.total})` : ''}
      </p>}
      {error && <p role="alert" style={{ color: 'var(--color-error)' }}>{error}</p>}
      {recoveryError && <p role="alert" style={{ color: 'var(--color-error)' }}>
        {recoveryError} <button type="button" className="underline" onClick={retry}>Retry connection</button>
      </p>}
      {failures.length > 0 && <details>
        <summary className="cursor-pointer">References needing review ({failures.length})</summary>
        <ul className="mt-1 space-y-1">{failures.map((failure, i) =>
          <li key={`${failure.index}-${i}`}>[{failure.index}] {failure.message}</li>)}</ul>
      </details>}
      {previousRuns.length > 0 && <details>
        <summary className="cursor-pointer">Previous re-extractions ({previousRuns.length})</summary>
        <ul className="mt-1 space-y-1">{previousRuns.map(run => <li key={run.operation_id}>
          {run.status === 'completed' ? 'Completed' : run.status === 'cancelled' ? 'Cancelled' : 'Interrupted'}: {run.error_message || run.progress?.message}
        </li>)}</ul>
      </details>}
    </section>
  ) : null
}
