import { useEffect, useMemo, useRef, useState } from 'react'
import { exportCheckFile, exportBatchFile, getExportCapabilities } from '../../utils/api'
import ShareAnimationCanvas from './ShareAnimationCanvas'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import { buildReferenceSummary, getReviewList } from '../../utils/referenceStatus'
import { filterIssuesForStyle } from '../../utils/formatters'

import { downloadBlob, reportDownloadName, FORMATS } from '../../utils/reportDownload'
import { CloseIcon, DownloadIcon, CheckmarkIcon } from '../Detail/DetailIcons'
import { metaParts } from '../Detail/detailModel'
import '../Detail/DetailButton.scss'
import '../Detail/ShareDialog.scss'

const BUILT_IN_LIST_IDS = new Set(['further_checks', 'could_not_find'])
const PDF_UNAVAILABLE = 'PDF export is unavailable on this server — choose another format.'

async function exportErrorDetail(error) {
  let data = error?.response?.data
  if (typeof data?.text === 'function') {
    // Axios requests a Blob for downloads, including FastAPI's JSON error body.
    try { data = JSON.parse(await data.text()) } catch { return '' }
  }
  return typeof data?.detail === 'string' ? data.detail : ''
}

export default function ShareModal({ checkId, batchId, title, detailSummary, onClose }) {
  const dialogRef = useRef(null)
  useEffect(() => {
    const dialog = dialogRef.current
    if (!dialog.open) {
      if (typeof dialog.showModal === 'function') dialog.showModal()
      else dialog.setAttribute('open', '')
    }
    return () => { if (typeof dialog.close === 'function') dialog.close(); else dialog.removeAttribute('open') }
  }, [])
  const isBatch = !!batchId
  const checkStore = useCheckStore()
  const selectedCheck = useHistoryStore((s) => s.selectedCheck)
  const selectedBatch = useHistoryStore((s) => s.selectedBatch)
  const customLists = useMemo(() => {
    const checks = isBatch
      ? (selectedBatch?.batch_id === batchId ? selectedBatch.checks || [] : [])
      : (selectedCheck?.id === checkId ? [selectedCheck] : [])
    const lists = checks.flatMap((check) => (check.reference_lists || []).map((list) => ({
      ...list, paper: check.paper_title || `Check ${check.id}`,
    })))
      .filter((list) => !BUILT_IN_LIST_IDS.has(list.id))
    const uniqueLists = [...new Map(lists.map((list) => [list.id, list])).values()]
    return uniqueLists.map((list) => ({
      ...list,
      label: uniqueLists.some((other) => other.id !== list.id && other.name === list.name)
        ? `${list.name} (${list.paper})`
        : list.name,
    }))
  }, [isBatch, selectedBatch, batchId, selectedCheck, checkId])
  const [selectedListIds, setSelectedListIds] = useState(null)
  const selectedLists = selectedListIds === null
    ? null
    : customLists.filter((list) => selectedListIds.includes(list.id)).map((list) => list.id)
  const [isDownloading, setIsDownloading] = useState(false)
  const [fmt, setFmt] = useState('html')
  const [corrections, setCorrections] = useState(false)
  const [error, setError] = useState('')
  const [pdfUnavailable, setPdfUnavailable] = useState('')
  useEffect(() => {
    let active = true
    getExportCapabilities().then(({ data }) => {
      if (active && data?.pdf === false) setPdfUnavailable((reason) => reason || data.pdf_reason || PDF_UNAVAILABLE)
    }).catch(() => {
      // Older servers (and transient failures) can still respond to a download request.
    })
    return () => { active = false }
  }, [])
  const canDownload = !isDownloading && selectedLists?.length !== 0 && !(fmt === 'pdf' && pdfUnavailable)
  // Walkthrough animation control. R23: the canvas now PLAYS ONCE and FREEZES
  // on its final frame (loop=false is its default), so it must STAY MOUNTED —
  // we no longer unmount it after a timer (that blanked the top of the banner).
  // `animKey` forces a fresh canvas mount so the animation re-triggers from
  // frame zero every time the modal opens; ShareModal is conditionally rendered
  // by its parent, so it mounts fresh on every open and `animKey` bumps once
  // per open (close+reopen replays once, then holds). No record/download button:
  // it's a live, self-contained preview.
  const [animKey, setAnimKey] = useState(0)
  useEffect(() => {
    // Mount-only: fires exactly once per open.
    setAnimKey((k) => k + 1)
  }, [])

  // Best-effort summary for the downloadable report and the animation.
  // The animation's reference / warning / error counts MUST equal the numbers
  // the app's Summary bar shows, so they are derived from the very same source
  // of truth (buildReferenceSummary → getEffectiveReferenceStatus), not a
  // separate, looser recompute.
  //
  // R48: the canonical summary is STYLE-AWARE (matching StatsSection/HealthBadge):
  // the active citation style can suppress style-conforming warnings, which moves
  // the verified/warning boundary. We replicate StatsSection's filterIssuesForStyle
  // pass so the summary passed to the export is identical to the report card the
  // user is looking at — that is what removes the export's verified/warning
  // off-by-one (30/8/82% badge vs 29/9/80% export).
  const styleFormat = useStyleStore((s) => s.format)
  const summary = useMemo(() => {
    const savedCheck = selectedCheck?.id === checkId ? selectedCheck : null
    const currentCheck = checkStore.currentCheckId === checkId ? checkStore : null
    const rawRefs = savedCheck?.results ?? currentCheck?.references ?? []
    // The share dialog only opens on a finished check, so treat it as complete
    // (respect an explicit status if one is present on the selected check).
    const rawStatus = (savedCheck?.status || currentCheck?.status || '').toLowerCase()
    const isComplete = rawStatus ? !['in_progress', 'pending', 'checking', 'queued', 'processing', 'started'].includes(rawStatus) : true
    // Style-filter each ref's issues exactly as StatsSection does before counting.
    const refs = (Array.isArray(rawRefs) ? rawRefs : []).map((r) => {
      if (!r) return r
      const fe = filterIssuesForStyle(r.errors, r, styleFormat)
      const fw = filterIssuesForStyle(r.warnings, r, styleFormat)
      if (fe === r.errors && fw === r.warnings) return r
      return { ...r, errors: fe, warnings: fw }
    })
    // Pull whatever aggregate stats the surface already has so progress totals
    // are honoured; reference buckets are recomputed from the refs themselves.
    const aggregate = savedCheck || currentCheck?.stats || {}
    const s = buildReferenceSummary({ stats: aggregate, references: refs, isComplete })
    const stats = {
      total: s.processedRefs || refs.length,
      verified: s.references.verified,
      warnings: s.references.warnings,
      // Mirror the StatsSection results bar exactly.
      errors: s.references.errors,
    }
    // `canonical` is the full style-aware buildReferenceSummary result handed to
    // the export so the file shows the SAME counts + citation-health % the user
    // sees in the badge / report card.
    // The full report includes filed references, which the app summary excludes.
    const matchesReportScope = refs.length > 0 && refs.every((ref) => getReviewList(ref) === 'automated')
    return { stats, canonical: matchesReportScope ? s : undefined }
  }, [selectedCheck, checkStore, checkId, styleFormat])

  const handleDownload = async () => {
    setIsDownloading(true)
    setError('')
    const minShow = new Promise((r) => setTimeout(r, 1800))
    try {
      const opts = { fmt, corrections }
      if (selectedLists !== null) opts.review_lists = selectedLists
      // R48: hand the FE's canonical (style-aware) summary to the single-check
      // export so its counts + citation-health match the badge / report card.
      // Batch exports aggregate many checks server-side, so they keep the
      // server computation.
      const req = isBatch
        ? exportBatchFile(batchId, opts)
        : exportCheckFile(checkId, { ...opts, summary: selectedLists === null ? summary.canonical : undefined })
      const [res] = await Promise.all([req, minShow])
      const ext = FORMATS.find((f) => f.id === fmt)?.ext || 'html'
      // The server title can differ from the display title (e.g. original upload name).
      const disposition = res.headers?.['content-disposition']
      const serverName = /^attachment; filename="([A-Za-z0-9._-]+)"$/i.exec(disposition || '')?.[1]
      // Older servers may name a Word report exactly like the upload.
      const marker = `SourceVerifier-report.${ext}`
      const isReportName = serverName === marker || serverName?.endsWith(`-${marker}`)
      downloadBlob(res.data, isReportName ? serverName : reportDownloadName(title, ext))
    } catch (e) {
      const detail = await exportErrorDetail(e)
      if (fmt === 'pdf' && e?.response?.status === 501) {
        setPdfUnavailable(detail || PDF_UNAVAILABLE)
        setError(detail || PDF_UNAVAILABLE)
      } else {
        setError(detail || e?.message || 'Export failed')
      }
    } finally {
      setIsDownloading(false)
    }
  }

  const formatLabel = FORMATS.find((f) => f.id === fmt)?.label
  const visibleTotal = detailSummary?.total ?? summary.stats.total
  const summaryParts = detailSummary ? metaParts(detailSummary.counts) : [
    ['verified', summary.stats.verified, 'verified'],
    ['warning', summary.stats.warnings, summary.stats.warnings === 1 ? 'warning' : 'warnings'],
    ['error', summary.stats.errors, summary.stats.errors === 1 ? 'error' : 'errors'],
  ].filter(([, n]) => n > 0)
  const checkbox = (key, label, checked, onChange) => (
    <label key={key} className="sv-share__check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="sv-share__box" aria-hidden="true">{checked && <CheckmarkIcon size={12} />}</span>
      {label}
    </label>
  )

  return (
    <dialog ref={dialogRef} className="sv-share" aria-labelledby="sv-share-title"
      onCancel={(event) => { event.preventDefault(); onClose() }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose() }}>
      <div className="sv-share__head">
        <div className="sv-share__titles">
          <h2 id="sv-share-title" className="sv-share__title">{isBatch ? 'Share batch results' : 'Share results'}</h2>
          <p className="sv-share__sub">{(title ? title + ' · ' : '') + 'summary, verdict and the selected references'}</p>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="no-hover-fx sv-share__close"><CloseIcon size={20} /></button>
      </div>

      <div className="sv-share__body">
        {!isBatch && visibleTotal > 0 && (
          <div className="sv-share__summary">
            <strong>{visibleTotal + (visibleTotal === 1 ? ' reference' : ' references')}</strong>
            {summaryParts.map(([status, n, word]) => (
              <span key={status} className={'sv-share__count sv-share__count--' + status}><span aria-hidden="true" />{n + ' ' + word}</span>
            ))}
          </div>
        )}
        {!isBatch && summary.stats.total > 0 && (
          // The animated summary is not part of the frames; it stays one click away.
          <details className="sv-share__preview">
            <summary className="no-hover-fx">Animated summary</summary>
            <ShareAnimationCanvas key={animKey} title={title} stats={summary.stats} height={248} />
          </details>
        )}

        <p className="sv-share__label" id="sv-share-format">Format</p>
        <div className="sv-share__formats" role="group" aria-labelledby="sv-share-format">
          {FORMATS.map((f) => {
            const unavailable = f.id === 'pdf' && !!pdfUnavailable
            return (
              <button key={f.id} type="button" onClick={() => setFmt(f.id)} aria-pressed={fmt === f.id}
                disabled={unavailable} aria-describedby={unavailable ? 'sv-share-pdf-unavailable' : undefined}
                className={'no-hover-fx sv-share__format' + (fmt === f.id ? ' is-selected' : '')}>{f.label}</button>
            )
          })}
        </div>
        {!(fmt === 'pdf' && pdfUnavailable) && <p className="sv-share__helper">{FORMAT_HELP[fmt]}</p>}
        {pdfUnavailable && pdfUnavailable !== error && (
          <p className="sv-share__helper" id="sv-share-pdf-unavailable">{pdfUnavailable}</p>
        )}

        <fieldset className="sv-share__include" disabled={isDownloading}>
          <legend className="sv-share__label">Include</legend>
          <div role="group" aria-label="References to download">
            {checkbox('full', 'Full reference list', selectedListIds === null, (checked) => setSelectedListIds(checked ? null : []))}
            {customLists.map((list) => checkbox(list.id, list.label, selectedLists?.includes(list.id) ?? false, (checked) => setSelectedListIds(checked
              ? [...(selectedLists || []), list.id]
              : selectedLists.filter((id) => id !== list.id))))}
          </div>
          {checkbox('corrections', 'Suggested corrections', corrections, setCorrections)}
        </fieldset>

        {isDownloading && <p className="sv-share__helper" role="status">{'Building your ' + formatLabel + ' report…'}</p>}
        {error && <p className="sv-share__error" role="alert"
          id={error === pdfUnavailable ? 'sv-share-pdf-unavailable' : undefined}>{error}</p>}
      </div>

      <div className="sv-share__foot">
        <p className="sv-share__note">The file is saved to your computer. Nothing is sent to anyone.</p>
        <button type="button" className="no-hover-fx sv-dbtn sv-dbtn--tertiary sv-dbtn--sm" style={{ inlineSize: 76, paddingInlineStart: 16 }} onClick={onClose}>
          <span className="sv-dbtn__label">Cancel</span>
        </button>
        <button type="button" onClick={handleDownload} disabled={!canDownload}
          className="no-hover-fx sv-dbtn sv-dbtn--primary sv-dbtn--sm sv-dbtn--icon sv-share__download" style={{ paddingInlineStart: 16 }}>
          <span className="sv-dbtn__label">{isDownloading ? 'Preparing…' : 'Download ' + formatLabel}</span>
          <DownloadIcon size={16} className="sv-dbtn__icon" />
        </button>
      </div>
    </dialog>
  )
}

const FORMAT_HELP = {
  html: 'Self-contained web page that opens in any browser.',
  pdf: 'Print-ready document with the same content.',
  md: 'Plain text with Markdown formatting that language models can read.',
  docx: 'Word document you can edit.',
}
