import { useEffect, useId, useRef, useState } from 'react'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import { createFolder, exportFolderFile, getFolders, getFolderChecks, moveFolderChecks, renameFolder, unlinkFolderCheck } from '../../utils/api'
import { downloadBlob, downloadName, FORMATS } from '../../utils/reportDownload'
import { DELETES_SOURCE } from '../../utils/uploadFiles'
import EmptyPanel from '../Pages/EmptyPanel'
import StartDialog from '../Start/StartDialog'
import StatusStrip, { StatusLegend } from '../Start/StatusStrip'
import { ChevronRightIcon, EditIcon, FolderIcon, UploadIcon } from '../Start/StartIcons'
import { AddIcon, ChevronDownIcon, DownloadIcon } from './ShellIcons'
import { FOLDER_LEGEND, checkTitle, folderDocuments, folderMeta, folderSummary, plural } from './folderModel'
import '../Start/StartPage.scss'
import '../Pages/Pages.scss'
import './MyFolders.scss'

const message = (error) => typeof error?.response?.data?.detail === 'string'
  ? error.response.data.detail : 'The request failed. Please try again.'
// The submit button names the action; only creating differs from its heading.
const submitLabels = { create: 'Create folder' }
const headings = { create: 'New folder', rename: 'Rename folder', move: 'Add documents', quick: 'Add to folder', export: 'Export results', delete: 'Delete check' }

/** One document of the open folder (Figma 134:5369): title, squares, status and its actions. */
function FolderDocument({ entry, busy, onOpen, onUnlink, onDelete }) {
  const { check, title, totalRefs, summary, description } = entry
  return (
    <li className="sv-folder-doc">
      <div className="sv-folder-doc__info">
        <button type="button" className="no-hover-fx sv-folder-doc__open" onClick={() => onOpen(check.id)}>{title}</button>
        <span className="sv-folder-doc__refs">{plural(totalRefs, 'reference', 'references')}</span>
      </div>
      <div className="sv-folder-doc__strip">{summary && <StatusStrip counts={summary.counts} />}</div>
      <p className={'sv-folder-doc__status' + (description ? ' sv-folder-doc__status--' + description.tone : '')}>
        {description && <><strong>{description.headline}</strong>{description.detail && <> {description.detail}</>}</>}
      </p>
      <details className="sv-folder-doc__menu">
        <summary aria-label={'Actions for ' + title}>⋯</summary>
        <div className="sv-folder-doc__actions">
          <button type="button" className="no-hover-fx sv-link" disabled={busy} onClick={() => onUnlink(check)}>Remove from folder</button>
          <button type="button" className="no-hover-fx sv-link sv-folder-doc__delete" disabled={busy} onClick={() => onDelete(check)}>Delete check</button>
        </div>
      </details>
      <span className="sv-folder-doc__chevron" aria-hidden="true"><ChevronRightIcon size={16} /></span>
    </li>
  )
}

/**
 * My folders (Figma 134:3794, empty 152:9926): private folders of completed
 * checks. One folder is open at a time; its documents are loaded on demand.
 * The page title is the view's h1; folders and the empty panel follow as h2.
 */
export default function MyFolders({ mainId, onOpenCheck, onUpload, recentToFile }) {
  const recent = useHistoryStore((state) => state.history)
  const deleteCheck = useHistoryStore((state) => state.deleteCheck)
  const style = useStyleStore((state) => state.format)
  const [folders, setFolders] = useState(null)
  const [folderId, setFolderId] = useState(null)
  const [detail, setDetail] = useState(null)
  const [revision, refresh] = useState(0)
  const [dialog, setDialog] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [dialogError, setDialogError] = useState('')
  const heading = useRef(null)
  const detailHeading = useRef(null)
  const dialogLauncher = useRef(null)
  const focusDetailAfterUpdate = useRef(false)
  const idPrefix = useId()
  const folder = folders?.find((item) => item.id === folderId)
  const checks = detail?.id === folderId && detail.revision === revision ? detail.checks : null
  const documents = checks ? folderDocuments(checks, recent, style) : []
  const overall = folderSummary(documents)

  useEffect(() => {
    if (busy || dialog) return
    if (focusDetailAfterUpdate.current) {
      focusDetailAfterUpdate.current = false
      detailHeading.current?.focus()
    } else if (dialogLauncher.current?.isConnected) {
      dialogLauncher.current.focus()
    }
    dialogLauncher.current = null
  }, [busy, dialog])

  useEffect(() => { heading.current?.focus() }, [])
  useEffect(() => {
    const controller = new AbortController()
    getFolders(controller.signal).then(({ data }) => {
      if (!controller.signal.aborted) setFolders(data)
    }).catch((failure) => { if (!controller.signal.aborted) setError(message(failure)) })
    return () => controller.abort()
  }, [revision])
  useEffect(() => {
    if (folderId == null) return
    const controller = new AbortController()
    getFolderChecks(folderId, controller.signal).then(({ data }) => {
      if (!controller.signal.aborted) setDetail({ id: folderId, revision, checks: data })
    }).catch((failure) => { if (!controller.signal.aborted) setError(message(failure)) })
    return () => controller.abort()
  }, [folderId, revision])

  const open = (type, check) => {
    dialogLauncher.current = document.activeElement
    setDialogError('')
    setDialog({ type, check, name: type === 'rename' ? folder.name : '', term: '', note: '', ids: [], format: 'html' })
  }
  useEffect(() => {
    if (!recentToFile) return
    dialogLauncher.current = heading.current
    setDialogError('')
    setDialog({ type: 'quick', check: recentToFile.check, destination: '' })
  }, [recentToFile])

  const patch = (change) => setDialog((current) => ({ ...current, ...change }))
  const mutate = async (action, { inDialog = true, reload = true, focusDetail = false } = {}) => {
    setBusy(true)
    setError('')
    setDialogError('')
    try {
      await action()
      if (reload) refresh((n) => n + 1)
      if (focusDetail) focusDetailAfterUpdate.current = true
      if (inDialog) setDialog(null)
    } catch (failure) {
      (inDialog ? setDialogError : setError)(message(failure))
    } finally { setBusy(false) }
  }
  const submit = () => mutate(async () => {
    if (dialog.type === 'create') {
      const { data } = await createFolder({ name: dialog.name.trim(), term: dialog.term.trim() || null, note: dialog.note.trim() || null })
      setFolderId(data.id)
    } else if (dialog.type === 'rename') await renameFolder(folderId, dialog.name.trim())
    else if (dialog.type === 'move') await moveFolderChecks(folderId, dialog.ids)
    else if (dialog.type === 'quick') {
      const target = Number(dialog.destination)
      await moveFolderChecks(target, [dialog.check.id])
      setFolderId(target)
    }
    else if (dialog.type === 'delete') await deleteCheck(dialog.check.id)
    else if (dialog.type === 'export') {
      const format = FORMATS.find((item) => item.id === dialog.format)
      try {
        const { data } = await exportFolderFile(folderId, format.id)
        downloadBlob(data, downloadName(folder.name, format.ext))
      } catch (failure) {
        const data = failure?.response?.data
        if (typeof data?.text === 'function') {
          try { failure.response.data = JSON.parse(await data.text()) } catch { /* use generic error */ }
        }
        throw failure
      }
    }
  }, { reload: dialog.type !== 'export', focusDetail: dialog.type === 'delete' })
  const toggleFolder = (id) => {
    setError('')
    setDetail(null)
    setFolderId(id === folderId ? null : id)
  }
  const existing = new Set(checks?.map((check) => check.id))
  const candidates = recent.filter((check) => check.id > 0)
  const canSubmit = dialog?.type === 'quick' ? !!dialog.destination : dialog && (['delete', 'export'].includes(dialog.type) || (dialog.type === 'move' ? dialog.ids.length > 0 : dialog.name.trim() !== ''))
  const newFolderButton = (
    <button type="button" className="no-hover-fx sv-button sv-button--primary sv-page__action" disabled={busy} onClick={() => open('create')}>
      New folder<AddIcon size={16} />
    </button>
  )

  return (
    <main id={mainId} className="sv-page my-folders" aria-labelledby="my-folders-heading">
      <div className="sv-page__column">
        <div className="sv-page__head my-folders__head">
          <div className="sv-page__heading">
            <h1 id="my-folders-heading" className="sv-page__title" tabIndex={-1} ref={heading}>My folders</h1>
            <p className="sv-page__lead">A folder collects the documents of one course, so you see at a glance which of them need a closer look.</p>
          </div>
          {!!folders?.length && newFolderButton}
        </div>

        {error && <p role="alert" className="sv-page__alert"><span>{error}</span> <button type="button" className="no-hover-fx sv-link" onClick={() => { setError(''); refresh((n) => n + 1) }}>Retry</button></p>}
        {!folders && !error && <p role="status" className="sv-page__status">Loading folders…</p>}
        {folders?.length === 0 && (
          <EmptyPanel icon={<FolderIcon size={26} />} title="No folders yet" action={newFolderButton}>
            Create a folder for a course or a seminar, then add documents to it or move checks you already ran.
          </EmptyPanel>
        )}

        {!!folders?.length && <>
          <div className="my-folders__list-head">
            <p className="my-folders__count">{plural(folders.length, 'folder', 'folders')}</p>
            <StatusLegend statuses={FOLDER_LEGEND} />
          </div>
          <ul aria-label="Folders" className="my-folders__list">
            {folders.map((item) => {
              const isOpen = item.id === folderId
              const metaId = idPrefix + 'meta' + item.id
              return (
                <li key={item.id} className={'sv-folder' + (isOpen ? ' sv-folder--open' : '')}>
                  <div className="sv-folder__row">
                    <span className="sv-folder__chevron" aria-hidden="true">{isOpen ? <ChevronDownIcon size={18} /> : <ChevronRightIcon size={18} />}</span>
                    <div className="sv-folder__info">
                      <h2 className="sv-folder__name" ref={isOpen ? detailHeading : undefined} tabIndex={isOpen ? -1 : undefined}>
                        <button type="button" className="no-hover-fx sv-folder__toggle" aria-expanded={isOpen} aria-describedby={metaId}
                          disabled={busy} onClick={() => toggleFolder(item.id)}>{item.name}</button>
                      </h2>
                      <p className="sv-folder__meta" id={metaId}>{folderMeta(item)}</p>
                    </div>
                    <div className="sv-folder__strip">{isOpen && overall && <StatusStrip counts={overall.summary.counts} />}</div>
                    <p className={'sv-folder__status' + (isOpen && overall ? ' sv-folder__status--' + overall.description.tone : '')}>
                      {isOpen && overall && <>
                        <strong>{overall.description.headline}</strong>
                        {overall.description.detail && <span>{overall.description.detail}</span>}
                      </>}
                    </p>
                  </div>
                  {isOpen && (
                    <div className="sv-folder__documents">
                      <div className="sv-folder__bar">
                        <span className="sv-folder__bar-title">Documents, the ones that need you first</span>
                        <span className="sv-folder__bar-actions">
                          <button type="button" className="no-hover-fx sv-link" disabled={!checks || busy} onClick={() => open('move')}><UploadIcon size={14} />Add documents</button>
                          <button type="button" className="no-hover-fx sv-link" disabled={!checks?.length || busy} onClick={() => open('export')}><DownloadIcon size={14} />Export results</button>
                          <button type="button" className="no-hover-fx sv-link" disabled={busy} aria-label="Rename folder" onClick={() => open('rename')}><EditIcon size={14} />Rename</button>
                        </span>
                      </div>
                      {item.note && <p className="my-folders__note">Private note: {item.note}</p>}
                      {!checks && !error && <p role="status" className="sv-folder__hint">Loading checks…</p>}
                      {checks?.length === 0 && <p className="sv-folder__hint">No checks in this folder yet.</p>}
                      {!!checks?.length && <ul aria-label="Folder checks" className="sv-folder__checks">
                        {documents.map((entry) => (
                          <FolderDocument key={entry.check.id} entry={entry} busy={busy} onOpen={onOpenCheck}
                            onUnlink={(check) => mutate(() => unlinkFolderCheck(folderId, check.id), { inDialog: false, focusDetail: true })}
                            onDelete={(check) => open('delete', check)} />
                        ))}
                      </ul>}
                    </div>
                  )}
                </li>
              )
            })}
          </ul>
        </>}
      </div>

      {dialog && <StartDialog title={headings[dialog.type]} submitLabel={submitLabels[dialog.type]} busy={busy} canSubmit={!!canSubmit} danger={dialog.type === 'delete'} error={dialogError}
        onClose={() => setDialog(null)} onSubmit={submit}>
        {(dialog.type === 'create' || dialog.type === 'rename') && <label className="sv-field">
          <span className="sv-field__label">Folder name</span>
          <input className="sv-field__input" autoFocus required maxLength={120} value={dialog.name} onChange={(event) => patch({ name: event.target.value })} />
        </label>}
        {dialog.type === 'create' && <>
          <label className="sv-field">
            <span className="sv-field__label">Semester (optional)</span>
            <input className="sv-field__input" maxLength={80} value={dialog.term} onChange={(event) => patch({ term: event.target.value })} />
          </label>
          <label className="sv-field">
            <span className="sv-field__label">Private note (optional)</span>
            <textarea className="sv-textarea" rows={3} maxLength={1000} value={dialog.note} onChange={(event) => patch({ note: event.target.value })} />
          </label>
        </>}
        {dialog.type === 'move' && <fieldset className="my-folders__choices">
          <legend>Recent checks</legend>
          {!candidates.length && <p>No recent checks yet.</p>}
          {candidates.map((check) => {
            const filedHere = existing.has(check.id)
            const selected = dialog.ids.includes(check.id)
            const disabled = busy || filedHere || check.status !== 'completed' || (!selected && dialog.ids.length === 100)
            return <label key={check.id}>
              <input type="checkbox" checked={selected} disabled={disabled} onChange={(event) => patch({
                ids: event.target.checked ? [...dialog.ids, check.id] : dialog.ids.filter((id) => id !== check.id),
              })} />
              {checkTitle(check)}{filedHere ? ' (already in folder)' : check.status !== 'completed' ? ' (not completed)' : ''}
            </label>
          })}
          <p>Checks stay in Recent. Moving a check replaces its previous folder, if any.</p>
          {onUpload && <button type="button" className="no-hover-fx sv-link" disabled={busy} onClick={() => onUpload(folder)}>Upload new files instead</button>}
        </fieldset>}
        {dialog.type === 'quick' && <>
          <p>Move “{checkTitle(dialog.check)}” to a folder. The check will stay in Recent.</p>
          {folders?.length ? <label className="sv-field">
            <span className="sv-field__label">Destination folder</span>
            <select className="sv-field__input" autoFocus value={dialog.destination} onChange={(event) => patch({ destination: event.target.value })}>
              <option value="">Select a folder</option>
              {folders.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label> : <p>{error || (folders ? 'Create a folder first, then add this check from Recent.' : 'Loading folders…')}</p>}
        </>}
        {dialog.type === 'export' && <fieldset className="my-folders__choices">
          <legend>Report format</legend>
          {FORMATS.map((format) => <label key={format.id}>
            <input type="radio" name="report-format" value={format.id} checked={dialog.format === format.id}
              onChange={() => patch({ format: format.id })} /> {format.label}
          </label>)}
          <p>Downloads the completed checks in this folder without the private note or semester.</p>
        </fieldset>}
        {dialog.type === 'delete' && <p>Delete “{checkTitle(dialog.check)}” from SourceVerifier, including Recent? {DELETES_SOURCE} This cannot be undone.</p>}
      </StartDialog>}
    </main>
  )
}
