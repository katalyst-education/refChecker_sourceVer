import { useEffect, useRef, useState } from 'react'
import { useAuthStore } from '../../stores/useAuthStore'
import { backfillSeenReferences, clearSeenReferences, listLibraryChecks, listSeenReferences, removeSeenReference } from '../../utils/api'
import { openExternal } from '../../utils/tauriBridge'
import EmptyPanel from '../Pages/EmptyPanel'
import StartDialog from '../Start/StartDialog'
import { ArrowLeftIcon, ArrowRightIcon, SearchIcon, TrashCanIcon } from '../Start/StartIcons'
import { BookIcon, ChevronDownIcon, LaunchIcon } from '../Shell/ShellIcons'
import ManageLibraryMenu from './ManageLibraryMenu'
import RemoveCheckReferencesDialog from './RemoveCheckReferencesDialog'
import { PAGE_SIZE, STATUS_FILTERS, canDeleteLibraryReferences, checkOptions, externalUrl, formatCount, isVerified, pageSummary, referenceMeta, references, searchUrl, skippedLegacyRows, storedVerdict } from './libraryModel'
import '../Start/StartPage.scss'
import '../Pages/Pages.scss'
import './Library.scss'

const failure = (error, fallback) => typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : fallback
const NO_GROWTH = { last_24_hours: 0, last_7_days: 0 }
const BACKFILL_HINT = 'Scans all completed checks again and adds their references. Duplicates are merged.'
const UNFILTERED = { q: '', status: 'all', offset: 0, checkId: null }

function ExternalLink({ item }) {
  const direct = externalUrl(item)
  const url = direct || searchUrl(item)
  if (!url) return <span className="sv-library__action" aria-hidden="true" />
  const title = item.title || 'this reference'
  return (
    <a className="sv-library__action" href={url} target="_blank" rel="noreferrer"
      aria-label={direct ? 'Open “' + title + '” at its source' : 'Search for “' + title + '”'}
      title={direct ? 'Open at the source' : 'Search for this title'}
      onClick={(event) => { if (window.__TAURI_INTERNALS__) { event.preventDefault(); openExternal(url) } }}>
      <LaunchIcon size={16} />
    </a>
  )
}

function LibraryRow({ item, onOpenCheck, onRemove, markStaying }) {
  const verified = isVerified(item)
  const verdict = storedVerdict(item)
  const title = item.title || '(no title)'
  return (
    <div role="row" className="sv-library__row">
      <div role="cell" className="sv-library__cell sv-library__cell--status">
        <span className={'sv-square sv-square--' + (verified ? 'verified' : 'unverified')} aria-hidden="true" />
        <span className="sv-library__status">
          {verified ? 'Verified' : 'Unverified'}
          {verdict && <span className="sv-library__verdict">Last result: {verdict}</span>}
        </span>
      </div>
      <div role="cell" className="sv-library__cell sv-library__cell--reference">
        <span className="sv-library__title">{title}</span>
        <span className="sv-library__meta">{referenceMeta(item)}</span>
        {markStaying && item.stays && <span className="sv-library__stays">Stays in the library: also seen in other checks</span>}
      </div>
      <div role="cell" className="sv-library__cell sv-library__cell--found" data-label="Found in">{item.matched_db || '–'}</div>
      <div role="cell" className="sv-library__cell sv-library__cell--seen" data-label="Seen">{formatCount(item.times_seen)}×</div>
      <div role="cell" className="sv-library__cell sv-library__cell--last" data-label="Last seen in">
        {item.last_seen_check_id
          ? <button type="button" className="no-hover-fx sv-library__check" title={item.last_seen_paper_title || undefined}
              onClick={() => onOpenCheck?.(item.last_seen_check_id)}>{item.last_seen_paper_title || 'Check #' + item.last_seen_check_id}</button>
          : '–'}
      </div>
      <div role="cell" className="sv-library__cell sv-library__cell--actions">
        <ExternalLink item={item} />
        {onRemove && <button type="button" className="no-hover-fx sv-library__action" aria-label={'Remove “' + title + '” from the library'} title="Remove from the library"
          onClick={() => onRemove(item)}><TrashCanIcon size={16} /></button>}
      </div>
    </div>
  )
}

/** Names the chosen check and offers to take its references out of the library, whatever the search shows of them. */
function CheckBar({ title, total, shown, skipped, onRemove, onShowAll }) {
  const part = shown < total
  return (
    <div className="sv-library__bar" role="region" aria-label="References of this check">
      <span>{references(total) + ' from “' + title + '”' + (part ? ', ' + formatCount(shown) + ' shown' : '')}</span>
      {onRemove && total > 0 && <button type="button" className="no-hover-fx" onClick={onRemove}>
        {part ? 'Remove all ' + references(total) : 'Remove these references'}<TrashCanIcon size={16} /></button>}
      <button type="button" className="no-hover-fx" onClick={onShowAll}>Show all checks</button>
      {skipped > 0 && <p className="sv-library__skipped">{skippedLegacyRows(skipped)}</p>}
    </div>
  )
}

/**
 * Reference library (Figma 136:3832 populated, 152:10841 empty): every
 * reference from the checks, stored once. Search, check and status filter and
 * paging run on the server (GET /api/references/seen).
 */
export default function ReferenceLibrary({ onOpenCheck, onStartCheck }) {
  const canDelete = useAuthStore(canDeleteLibraryReferences)
  const [request, setRequest] = useState({ ...UNFILTERED, revision: 0 })
  const [checks, setChecks] = useState([])
  const [term, setTerm] = useState('')
  const [loaded, setLoaded] = useState(null)
  const [loadError, setLoadError] = useState(null)
  const [dialog, setDialog] = useState(null)
  const [busy, setBusy] = useState(false)
  const [scanning, setScanning] = useState(false)
  const [notice, setNotice] = useState('')
  const [choosingRemoval, setChoosingRemoval] = useState(false)
  const checkFilter = useRef(null)
  const title = useRef(null)
  const [titleFocus, focusTitle] = useState(0)
  const reload = (change = {}) => setRequest(current => ({ ...current, ...change, revision: current.revision + 1 }))

  // Keep the controls mounted, but never render actionable rows from another request.
  const library = loaded?.data
  const data = loaded?.request === request ? library : null
  const error = loadError?.request === request ? loadError.message : null
  const loading = !data && !error

  useEffect(() => {
    let stale = false
    listSeenReferences(PAGE_SIZE, request.offset, request.q || null, request.status === 'all' ? null : request.status, ...(request.checkId ? [request.checkId] : []))
      .then(({ data: body }) => {
        if (stale) return
        const total = body.total || 0
        const items = body.items || []
        const matched = body.matched ?? total
        // A page behind the end (rows were removed meanwhile): go to the last page.
        if (!items.length && request.offset > 0 && matched > 0) {
          setRequest(current => ({ ...current, offset: Math.floor((matched - 1) / PAGE_SIZE) * PAGE_SIZE }))
          return
        }
        setLoaded({ request, data: {
          items, total, matched, counts: body.counts, growth: body.recent_growth || NO_GROWTH, dbPath: body.db_path || '',
          ofCheck: request.checkId && body.check ? { total: body.check.removed + body.check.kept, skipped: body.check.skipped ?? 0 } : null,
        } })
      })
      .catch((problem) => {
        if (stale) return
        // The chosen check was deleted meanwhile.
        if (request.checkId && problem?.response?.status === 404) setRequest(current => ({ ...current, checkId: null, offset: 0 }))
        else setLoadError({ request, message: failure(problem, 'The library could not be loaded. Please try again.') })
      })
    return () => { stale = true }
  }, [request])

  // Without the list of checks the library still works, only unfiltered.
  useEffect(() => {
    let stale = false
    listLibraryChecks().then(({ data: body }) => { if (!stale) setChecks(checkOptions(body?.checks || [])) }).catch(() => {})
    return () => { stale = true }
  }, [request.revision])

  // The page takes focus only once the dialog that had it is gone.
  useEffect(() => { if (titleFocus) title.current?.focus() }, [titleFocus])

  // The search runs on the server; wait for a pause in typing before asking.
  useEffect(() => {
    const timer = setTimeout(() => setRequest(current => (
      current.q === term.trim() ? current : { ...current, q: term.trim(), offset: 0 })), 250)
    return () => clearTimeout(timer)
  }, [term])

  useEffect(() => {
    const onCheckDone = () => setRequest(current => ({ ...current, revision: current.revision + 1 }))
    window.addEventListener('refchecker:check-completed', onCheckDone)
    return () => window.removeEventListener('refchecker:check-completed', onCheckDone)
  }, [])

  const backfill = async () => {
    setScanning(true)
    setNotice('Scanning earlier checks…')
    try {
      const { data: d = {} } = await backfillSeenReferences()
      setNotice('Scanned ' + (d.walked_checks ?? 0) + ' checks (' + (d.walked_refs ?? 0) + ' references): ' + (d.inserted ?? 0) + ' new, '
        + (d.updated ?? 0) + ' already known, ' + (d.skipped_no_identity ?? 0) + ' skipped without an identifier.' + (d.errors ? ' ' + d.errors + ' errors.' : ''))
      reload({ offset: 0 })
    } catch (problem) {
      setNotice('Earlier checks could not be scanned: ' + failure(problem, problem?.message || 'unknown error'))
    } finally { setScanning(false) }
  }

  const submitDialog = async () => {
    if (dialog.type === 'remove' && (!data || dialog.request !== request)) return
    setBusy(true)
    try {
      if (dialog.type === 'clear') {
        await clearSeenReferences()
        setNotice('')
        setChoosingRemoval(false)
        // An emptied library shows its empty state, whatever was filtered before.
        setTerm('')
        reload(UNFILTERED)
      } else {
        await removeSeenReference(dialog.item)
        // Removing the last row of a later page steps back one page.
        reload({ offset: data.items.length === 1 && request.offset > 0 ? request.offset - PAGE_SIZE : request.offset })
      }
      setDialog(null)
      // The button that opened the dialog is gone or about to go: keep focus on the page.
      focusTitle(count => count + 1)
    } catch (problem) {
      setDialog(current => ({ ...current, error: failure(problem, 'The request failed. Please try again.') }))
    } finally { setBusy(false) }
  }

  const onCheckRemoved = (text) => {
    setDialog(null)
    setNotice(text)
    setChoosingRemoval(false)
    setTerm('')
    reload(UNFILTERED)
    focusTitle(count => count + 1)
  }

  const onStaleCheck = () => {
    setDialog(current => ({ ...current, listReloaded: true }))
    reload()
  }

  const closeCheckDialog = () => {
    setDialog(null)
    // The reloaded list no longer has the button that opened the dialog.
    if (dialog.listReloaded) focusTitle(count => count + 1)
  }

  const showCheckFilter = (forRemoval) => {
    setChoosingRemoval(forRemoval)
    setRequest(current => current.checkId ? { ...current, checkId: null, offset: 0 } : current)
    checkFilter.current?.focus()
  }

  const chosenCheck = request.checkId ? checks.find(check => check.id === request.checkId) : null
  const ofCheck = chosenCheck && data?.ofCheck
  const filtered = !!request.q || request.status !== 'all' || !!request.checkId
  const isEmptyLibrary = !!data && data.total === 0 && !filtered && !error
  const pager = data && pageSummary({ offset: request.offset, shown: data.items.length, matched: data.matched })
  const growth = data?.growth || NO_GROWTH

  return (
    <div className="sv-page sv-library">
      <div className="sv-page__column">
        <div className="sv-page__head sv-library__head">
          <div className="sv-page__heading">
            <h1 className="sv-page__title" tabIndex={-1} ref={title}>Reference library</h1>
            <p className="sv-page__lead">The library merges references it recognizes as the same work, so a work usually appears once even when several checks cite it. “Seen” shows how often a work was recorded.</p>
          </div>
          {library && !isEmptyLibrary && <ManageLibraryMenu items={[
            { key: 'refresh', label: 'Refresh', disabled: loading, onSelect: () => reload() },
            { key: 'backfill', label: 'Add references from earlier checks', disabled: scanning, title: BACKFILL_HINT, onSelect: backfill },
            ...(canDelete ? [
              { key: 'remove-document', label: 'Remove references from one document…', disabled: !checks.length, onSelect: () => showCheckFilter(true) },
              { key: 'clear', label: 'Clear library', danger: true, icon: <TrashCanIcon size={16} />, onSelect: () => setDialog({ type: 'clear' }) },
            ] : []),
          ]} />}
        </div>

        {error && (
          <p role="alert" className="sv-page__alert">
            <span>{error}</span>
            <button type="button" className="no-hover-fx sv-link" onClick={() => reload()}>Try again</button>
          </p>
        )}
        {library && notice && <p role="status" className="sv-library__notice">{notice}</p>}
        {loading && <p role={notice ? undefined : 'status'} className="sv-page__status">Loading references…</p>}

        {isEmptyLibrary && (
          <EmptyPanel icon={<BookIcon size={26} />} title="Your library is empty"
            action={<button type="button" className="no-hover-fx sv-button sv-button--primary sv-page__action" onClick={() => onStartCheck?.()}>
              Check a document<ArrowRightIcon size={16} /></button>}>
            References are added automatically with your first check. There is nothing to set up.
          </EmptyPanel>
        )}

        {library && !isEmptyLibrary && (
          <>
            {canDelete && choosingRemoval && (
              <p id="sv-library-removal-help" className="sv-library__notice">
                Choose one document or scan, then use its removal button to preview what will change.
              </p>
            )}
            <div className="sv-library__toolbar">
              <label className="sv-library__search">
                <SearchIcon size={16} />
                <input type="search" aria-label="Search by title, author, venue, year or DOI" placeholder="Search by title, author, venue, year or DOI"
                  value={term} onChange={(event) => setTerm(event.target.value)} />
              </label>
              <span className="sv-library__checks">
                <select ref={checkFilter} aria-label="Show the references of one check" value={request.checkId || ''}
                  aria-describedby={canDelete && choosingRemoval ? 'sv-library-removal-help' : undefined} onChange={(event) => {
                  const checkId = Number(event.target.value) || null
                  setNotice('')
                  setRequest(current => ({ ...current, checkId, offset: 0 }))
                }}>
                  <option value="">From all checks</option>
                  {checks.map(({ id, label }) => <option key={id} value={id}>{label}</option>)}
                </select>
                <ChevronDownIcon size={16} />
              </span>
              <div className="sv-library__pills" role="group" aria-label="Status">
                {STATUS_FILTERS.map(({ id, label }) => (
                  <button key={id} type="button" className="no-hover-fx sv-library__pill" aria-pressed={request.status === id}
                    onClick={() => setRequest(current => ({ ...current, status: id, offset: 0 }))}>
                    {label}{data?.counts && <> {formatCount(data.counts[id])}</>}
                  </button>
                ))}
              </div>
            </div>

            {ofCheck && <CheckBar title={chosenCheck.title} total={ofCheck.total} shown={data.matched} skipped={ofCheck.skipped}
              onRemove={canDelete ? () => setDialog({ type: 'check', check: chosenCheck }) : null}
              onShowAll={() => showCheckFilter(false)} />}

            <div className="sv-library__panel">
              <div className="sv-library__table" role="table" aria-label="References" aria-busy={loading || undefined}>
                <div role="row" className="sv-library__header">
                  <div role="columnheader" className="sv-library__cell sv-library__cell--status">Status</div>
                  <div role="columnheader" className="sv-library__cell sv-library__cell--reference">Reference</div>
                  <div role="columnheader" className="sv-library__cell sv-library__cell--found">Found in</div>
                  <div role="columnheader" className="sv-library__cell sv-library__cell--seen">Seen</div>
                  <div role="columnheader" className="sv-library__cell sv-library__cell--last">Last seen in</div>
                  <div role="columnheader" className="sv-library__cell sv-library__cell--actions"><span className="sv-visually-hidden">Actions</span></div>
                </div>
                {data?.items.map(item => (
                  <LibraryRow key={item.identity_key} item={item} onOpenCheck={onOpenCheck} markStaying={!!ofCheck && canDelete}
                    onRemove={canDelete ? (target) => setDialog({ type: 'remove', item: target, request }) : undefined} />
                ))}
                {data?.items.length === 0 && (
                  <div role="row" className="sv-library__row sv-library__row--empty">
                    <div role="cell" className="sv-library__cell">{ofCheck?.total === 0
                      ? (ofCheck.skipped ? 'No library references can be matched with certainty to this check.' : 'The library has no references from this check.')
                      : request.q ? 'No references match this search.' : 'No references with this status.'}</div>
                  </div>
                )}
              </div>
              {pager && <div className="sv-library__pager">
                <span>{pager.range}</span>
                <span className="sv-library__pager-spacer" />
                <span>{pager.page}</span>
                <button type="button" className="no-hover-fx sv-library__page" disabled={!pager.hasPrevious}
                  onClick={() => setRequest(current => ({ ...current, offset: Math.max(0, current.offset - PAGE_SIZE) }))}><ArrowLeftIcon size={14} />Previous</button>
                <button type="button" className="no-hover-fx sv-library__page" disabled={!pager.hasNext}
                  onClick={() => setRequest(current => ({ ...current, offset: current.offset + PAGE_SIZE }))}>Next<ArrowRightIcon size={14} /></button>
              </div>}
            </div>
          </>
        )}

        {data && (
          <div className="sv-library__tools">
            {isEmptyLibrary ? (
              <>
                <button type="button" className="no-hover-fx sv-link" disabled={loading} onClick={() => reload()}>Refresh</button>
                <button type="button" className="no-hover-fx sv-link" disabled={scanning} title={BACKFILL_HINT} onClick={backfill}>Add references from earlier checks</button>
              </>
            ) : (growth.last_24_hours > 0 || growth.last_7_days > 0) && (
              <span className="sv-library__growth">+{formatCount(growth.last_24_hours)} in the last 24 hours · +{formatCount(growth.last_7_days)} in the last 7 days</span>
            )}
            {data.dbPath && <span className="sv-library__file" title={data.dbPath}>Library file: {data.dbPath.split(/[\\/]/).slice(-2).join('/')}</span>}
          </div>
        )}
      </div>

      {canDelete && dialog?.type === 'remove' && data && dialog.request === request && (
        <StartDialog title="Remove reference" danger busy={busy} error={dialog.error} onClose={() => setDialog(null)} onSubmit={submitDialog}>
          <p>Remove “{dialog.item.title || 'this reference'}” from the library? Existing checks stay as they are; the reference is added again the next time a check contains it.</p>
        </StartDialog>
      )}
      {canDelete && dialog?.type === 'check' && (
        <RemoveCheckReferencesDialog key={dialog.check.id} checkId={dialog.check.id} title={dialog.check.title}
          onClose={closeCheckDialog} onRemoved={onCheckRemoved} onStale={onStaleCheck} />
      )}
      {canDelete && dialog?.type === 'clear' && (
        <StartDialog title="Clear library" danger busy={busy} error={dialog.error} onClose={() => setDialog(null)} onSubmit={submitDialog}>
          <p>Remove all {formatCount(library?.total)} references from the library? Existing checks stay as they are. This cannot be undone.</p>
        </StartDialog>
      )}
    </div>
  )
}
