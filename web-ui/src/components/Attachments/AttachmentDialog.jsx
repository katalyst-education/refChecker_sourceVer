import { useEffect, useId, useRef, useState } from 'react'
import { formatFileSize } from '../../utils/formatters'
import { ACCEPTED_FILES, DEFAULT_LIMITS, limitsText, totalSize } from '../../utils/referenceFiles'
import { ChevronDownIcon, DocumentIcon } from '../Shell/ShellIcons'
import { CloseIcon, TrashCanIcon, UploadIcon, WarningAltIcon } from '../Start/StartIcons'
import './Attachments.scss'

const SHOWN_REFUSALS = 5
const fileCount = n => n + (n === 1 ? ' file' : ' files')

export function NotUsedYet({ children }) {
  return <p className="sv-attach__notice"><strong>Not used for verification yet.</strong>{children && <> {children}</>}</p>
}

function Refused({ files, onDismiss }) {
  if (!files.length) return null
  const archives = new Set(files.map(file => file.archive))
  const [archive] = archives
  return (
    <div role="alert" className="sv-attach__refused">
      <WarningAltIcon size={16} />
      <div>
        <strong>{fileCount(files.length) + (archives.size === 1 && archive ? ' in ' + archive : '') + (files.length === 1 ? ' was' : ' were') + ' not added'}</strong>
        {files.slice(0, SHOWN_REFUSALS).map((file, index) => <p key={index}>{file.name + ': ' + file.reason}</p>)}
        {files.length > SHOWN_REFUSALS && <p>{'and ' + (files.length - SHOWN_REFUSALS) + ' more'}</p>}
      </div>
      <button type="button" className="no-hover-fx sv-attach__tool" aria-label="Dismiss" onClick={onDismiss}><CloseIcon size={16} /></button>
    </div>
  )
}

/** "Belongs to reference": the options are built when the list is about to open, 100 files × 300 references are too many. */
function ReferenceSelect({ file, references, disabled, onAssign }) {
  const [opened, setOpened] = useState(false)
  const shown = opened ? references : references.filter(reference => reference.uid === file.reference)
  return (
    <span className="sv-select">
      <select className={'no-hover-fx' + (file.reference ? '' : ' is-none')} aria-label={'Reference of ' + file.name} value={file.reference ?? ''} disabled={disabled}
        onFocus={() => setOpened(true)} onPointerDown={() => setOpened(true)} onChange={event => onAssign(file, event.target.value || null)}>
        <option value="">Not assigned</option>
        {shown.map(reference => <option key={reference.uid} value={reference.uid}>{reference.label + ' ' + reference.title}</option>)}
      </select>
      <ChevronDownIcon size={16} className="sv-select__chevron" />
    </span>
  )
}

function MatchNote({ file, references, onAssign }) {
  const { state, reason, candidates } = file.match
  const known = candidates.map(uid => references.find(reference => reference.uid === uid)).filter(Boolean)
  if (state === 'uncertain' && known.length) {
    return (
      <p className="sv-attach__match sv-attach__match--open">
        <WarningAltIcon size={14} />
        <span><strong>Match uncertain:</strong>{' ' + known[0].label + ' ' + known[0].title + '. ' + reason}</span>
        <button type="button" className="no-hover-fx sv-link" aria-label={'Confirm ' + known[0].label + ' for ' + file.name} onClick={event => {
          event.currentTarget.closest('li').querySelector('select').focus() // This button goes away.
          onAssign(file, known[0].uid)
        }}>Confirm</button>
      </p>
    )
  }
  if (state === 'several') {
    return <p className="sv-attach__match sv-attach__match--open"><WarningAltIcon size={14} />
      <span>{reason + ' ' + known.map(reference => reference.label).join(', ') + '. Choose one.'}</span></p>
  }
  if (state === 'assigned') return <p className="sv-attach__match">{'Assigned automatically. ' + reason}</p>
  return state === 'chosen' || state === 'cleared' ? null : <p className="sv-attach__match">{reason}</p>
}

/**
 * "Reference files" dialog of the start page and of a check. With
 * `references` each file also says to which of them it belongs.
 */
export default function AttachmentDialog({ files, refused = [], limits = DEFAULT_LIMITS, busy = false, error = '', references = null,
  onAdd, onRemove, onAssign, onDismiss, onClose, children }) {
  const titleId = useId()
  const dialog = useRef(null)
  const input = useRef(null)
  const choose = useRef(null)
  const opener = useRef(document.activeElement)
  const removed = useRef(false)
  const [over, setOver] = useState(false)
  useEffect(() => {
    const node = dialog.current
    if (!node.open) node.showModal()
    choose.current.focus() // Otherwise the hidden file field has it.
    return () => {
      node.close()
      if (!document.activeElement || document.activeElement === document.body) opener.current?.focus()
    }
  }, [])
  // The button of a removed file is gone; keep the focus in the dialog.
  useEffect(() => {
    if (busy) return
    if (removed.current && !dialog.current.contains(document.activeElement)) choose.current.focus()
    removed.current = false
  }, [files, busy])

  const add = list => { if (list.length && !busy) onAdd(list) }
  // Everything dropped while the dialog is open belongs to it, never to the document field behind it.
  const drag = handle => event => {
    event.preventDefault()
    event.stopPropagation()
    handle?.(event)
  }
  const remove = file => {
    removed.current = true
    onRemove(file)
  }
  const assigned = references && files.filter(file => file.reference).length
  return (
    <dialog ref={dialog} className={'sv-dialog sv-attach' + (references ? ' sv-attach--wide' : '')} aria-labelledby={titleId} data-reference-files
      onCancel={event => { if (event.target === dialog.current) { event.preventDefault(); onClose() } }}
      onDragEnter={drag(() => setOver(true))} onDragOver={drag(() => setOver(true))} onDragLeave={drag(() => setOver(false))}
      onDrop={drag(event => { setOver(false); add([...event.dataTransfer.files]) })}>
      <h2 id={titleId} className="sv-dialog__title">Reference files</h2>
      <div className="sv-dialog__body">
        <p>{'Attach the sources your document cites. ' + limitsText(limits)}</p>
        <div className={'sv-dropzone sv-dropzone--bulk sv-attach__zone' + (over ? ' sv-dropzone--active' : '')} aria-busy={busy || undefined}
          onClick={() => { if (!busy) input.current.click() }}>
          <input ref={input} type="file" multiple accept={ACCEPTED_FILES} className="sv-visually-hidden" tabIndex={-1} aria-label="Choose reference files" disabled={busy}
            onClick={event => event.stopPropagation()} onChange={event => { add([...event.target.files]); event.target.value = '' }} />
          <UploadIcon size={24} className="sv-dropzone__icon" />
          <div className="sv-dropzone__text">
            <span className="sv-dropzone__title">{files.length ? 'Add more files' : 'Drag reference files here'}</span>
            <span className="sv-dropzone__hint">or <button ref={choose} type="button" className="no-hover-fx sv-link" disabled={busy}
              onClick={event => { event.stopPropagation(); input.current.click() }}>choose from your computer</button>
              {' · PDF, DOCX or HTML, or a ZIP with these files'}</span>
          </div>
        </div>
        {error && <p role="alert" className="sv-dialog__error">{error}</p>}
        <Refused files={refused} onDismiss={() => { choose.current.focus(); onDismiss() }} />
        <p role="status" className={busy ? 'sv-attach__busy' : 'sv-visually-hidden'}>{busy ? 'Saving…' : ''}</p>
        {files.length > 0 && (
          <div>
            <h3 className="sv-attach__heading">{fileCount(files.length) + ' · ' + formatFileSize(totalSize(files))
              + (references ? ' · ' + assigned + ' assigned to a reference' : '')}</h3>
            {references && <div className="sv-attach__columns" aria-hidden="true"><span>File</span><span>Belongs to reference</span></div>}
            <ul className="sv-attach__list" aria-label="Attached reference files">
              {files.map(file => (
                <li key={file.id}>
                  <DocumentIcon size={16} />
                  <span className="sv-attach__file"><span className="sv-attach__name" title={file.name}>{file.name}</span>
                    <span className="sv-attach__meta">{file.type + ' · ' + formatFileSize(file.size)}</span></span>
                  {references && <ReferenceSelect file={file} references={references} onAssign={onAssign}
                    disabled={['waiting', 'reading'].includes(file.match.state)} />}
                  <button type="button" className="no-hover-fx sv-attach__tool" aria-label={'Remove ' + file.name} title="Remove" disabled={busy} onClick={() => remove(file)}><TrashCanIcon size={16} /></button>
                  {references && <MatchNote file={file} references={references} onAssign={onAssign} />}
                </li>
              ))}
            </ul>
          </div>
        )}
        <NotUsedYet>The results are the same with or without these files.</NotUsedYet>
      </div>
      <div className="sv-dialog__actions"><button type="button" className="no-hover-fx sv-button sv-button--primary" onClick={onClose}>Done</button></div>
      {children}
    </dialog>
  )
}
