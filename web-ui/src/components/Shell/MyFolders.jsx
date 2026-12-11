import { useEffect, useRef, useState } from 'react'
import Button from '@carbon/react/es/components/Button/index.js'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { createFolder, exportFolderFile, getFolders, getFolderChecks, moveFolderChecks, renameFolder, unlinkFolderCheck } from '../../utils/api'
import { downloadBlob, safeName, FORMATS } from '../../utils/reportDownload'
import './MyFolders.scss'

const checkTitle = (check) => check.custom_label || check.paper_title || 'Check #' + check.id
const message = (error) => typeof error?.response?.data?.detail === 'string'
  ? error.response.data.detail : 'The request failed. Please try again.'
const headings = { create: 'New folder', rename: 'Rename folder', move: 'Add documents', quick: 'Add to folder', export: 'Export results', delete: 'Delete check' }

function FolderDialog({ title, children, busy, canSubmit, danger, onClose, onSubmit }) {
  const ref = useRef(null)
  useEffect(() => {
    const modal = ref.current
    modal.showModal()
    return () => modal.close()
  }, [])
  return <dialog ref={ref} className="my-folders__dialog" aria-labelledby="folder-dialog-title"
    onCancel={(event) => { event.preventDefault(); if (!busy) onClose() }}>
    <form onSubmit={(event) => { event.preventDefault(); if (!busy && canSubmit) onSubmit() }}>
      <h2 id="folder-dialog-title">{title}</h2>
      {children}
      <div className="my-folders__actions">
        <Button size="sm" kind="secondary" type="button" disabled={busy} onClick={onClose}>Cancel</Button>
        <Button size="sm" kind={danger ? 'danger' : 'primary'} type="submit" disabled={busy || !canSubmit}>{title}</Button>
      </div>
    </form>
  </dialog>
}

export default function MyFolders({ onBack, onOpenCheck, onUpload, recentToFile }) {
  const recent = useHistoryStore((state) => state.history)
  const deleteCheck = useHistoryStore((state) => state.deleteCheck)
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
  const folder = folders?.find((item) => item.id === folderId)
  const checks = detail?.id === folderId && detail.revision === revision ? detail.checks : null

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
        downloadBlob(data, safeName(folder.name) + '.' + format.ext)
      } catch (failure) {
        const data = failure?.response?.data
        if (typeof data?.text === 'function') {
          try { failure.response.data = JSON.parse(await data.text()) } catch { /* use generic error */ }
        }
        throw failure
      }
    }
  }, { reload: dialog.type !== 'export', focusDetail: dialog.type === 'delete' })
  const existing = new Set(checks?.map((check) => check.id))
  const candidates = recent.filter((check) => check.id > 0)
  const canSubmit = dialog?.type === 'quick' ? !!dialog.destination : dialog && (['delete', 'export'].includes(dialog.type) || (dialog.type === 'move' ? dialog.ids.length > 0 : dialog.name.trim() !== ''))

  return (
    <main className="my-folders" aria-labelledby="my-folders-heading">
      <div className="my-folders__actions">
        <Button size="sm" kind="ghost" onClick={onBack}>Recent checks</Button>
        <Button size="sm" disabled={busy} onClick={() => open('create')}>New folder</Button>
      </div>
      <h1 id="my-folders-heading" tabIndex={-1} ref={heading}>My folders</h1>
      {error && <p role="alert">{error} <button type="button" onClick={() => { setError(''); refresh((n) => n + 1) }}>Retry</button></p>}
      {!folders && !error && <p role="status">Loading folders…</p>}
      {folders?.length === 0 && <p>No folders yet. Create a folder to organise your completed checks.</p>}
      {!!folders?.length && <ul aria-label="Folders" className="my-folders__list">
        {folders.map((item) => <li key={item.id}>
          <Button size="sm" disabled={busy} kind={folderId === item.id ? 'secondary' : 'ghost'} aria-current={folderId === item.id ? 'true' : undefined}
            onClick={() => { if (item.id !== folderId) { setError(''); setDetail(null); setFolderId(item.id) } }}>{item.name} ({item.check_count})</Button>
        </li>)}
      </ul>}
      {folder && <section aria-labelledby="folder-heading" className="my-folders__detail">
        <h2 id="folder-heading" ref={detailHeading} tabIndex={-1}>{folder.name}</h2>
        {folder.term && <p>Semester: {folder.term}</p>}
        {folder.note && <p className="my-folders__note">Private note: {folder.note}</p>}
        <div className="my-folders__actions">
          <Button size="sm" disabled={!checks || busy} onClick={() => open('move')}>Add documents</Button>
          <Button size="sm" kind="secondary" disabled={!checks?.length || busy} onClick={() => open('export')}>Export results</Button>
          <Button size="sm" kind="ghost" disabled={busy} onClick={() => open('rename')}>Rename folder</Button>
        </div>
        {!checks && !error && <p role="status">Loading checks…</p>}
        {checks?.length === 0 && <p>No checks in this folder yet.</p>}
        {!!checks?.length && <ul aria-label="Folder checks" className="my-folders__list">
          {checks.map((check) => <li className="my-folders__check" key={check.id}>
            <Button size="sm" kind="ghost" onClick={() => onOpenCheck(check.id)}>{checkTitle(check)}</Button>
            <details>
              <summary aria-label={'Actions for ' + checkTitle(check)}>⋯</summary>
              <div className="my-folders__actions">
                <Button size="sm" kind="ghost" disabled={busy} onClick={() => mutate(() => unlinkFolderCheck(folderId, check.id), { inDialog: false, focusDetail: true })}>Remove from folder</Button>
                <Button size="sm" kind="danger--ghost" disabled={busy} onClick={() => open('delete', check)}>Delete check</Button>
              </div>
            </details>
          </li>)}
        </ul>}
      </section>}
      {dialog && <FolderDialog title={headings[dialog.type]} busy={busy} canSubmit={canSubmit} danger={dialog.type === 'delete'}
        onClose={() => setDialog(null)} onSubmit={submit}>
        {dialogError && <p role="alert">{dialogError}</p>}
        {(dialog.type === 'create' || dialog.type === 'rename') && <label>Folder name
          <input autoFocus required maxLength={120} value={dialog.name} onChange={(event) => patch({ name: event.target.value })} />
        </label>}
        {dialog.type === 'create' && <>
          <label>Semester (optional)
            <input maxLength={80} value={dialog.term} onChange={(event) => patch({ term: event.target.value })} />
          </label>
          <label className="my-folders__note-label">Private note (optional)
            <textarea maxLength={1000} value={dialog.note} onChange={(event) => patch({ note: event.target.value })} />
          </label>
        </>}
        {dialog.type === 'move' && <fieldset className="my-folders__candidates">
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
          {onUpload && <Button size="sm" kind="ghost" disabled={busy} onClick={() => onUpload(folder)}>Upload new files instead</Button>}
        </fieldset>}
        {dialog.type === 'quick' && <>
          <p>Move “{checkTitle(dialog.check)}” to a folder. The check will stay in Recent.</p>
          {folders?.length ? <label>Destination folder
            <select autoFocus value={dialog.destination} onChange={(event) => patch({ destination: event.target.value })}>
              <option value="">Select a folder</option>
              {folders.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label> : <p>{error || (folders ? 'Create a folder first, then add this check from Recent.' : 'Loading folders…')}</p>}
        </>}
        {dialog.type === 'export' && <fieldset>
          <legend>Report format</legend>
          {FORMATS.map((format) => <label key={format.id}>
            <input type="radio" name="report-format" value={format.id} checked={dialog.format === format.id}
              onChange={() => patch({ format: format.id })} /> {format.label}
          </label>)}
          <p>Downloads the completed checks in this folder without the private note or semester.</p>
        </fieldset>}
        {dialog.type === 'delete' && <p>Delete “{checkTitle(dialog.check)}” from SourceVerifier, including Recent? This cannot be undone.</p>}
      </FolderDialog>}
    </main>
  )
}
