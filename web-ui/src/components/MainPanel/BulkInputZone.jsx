import { useCallback, useId, useRef, useState } from 'react'
import { formatFileSize } from '../../utils/formatters'
import { parseBulkSources } from '../../utils/paperSources'
import { DocumentIcon } from '../Shell/ShellIcons'
import { CloseIcon, LayersIcon } from '../Start/StartIcons'

const BULK_EXTENSIONS = ['.pdf', '.txt', '.tex', '.latex', '.bib', '.bbl', '.docx', '.odt', '.rtf', '.md', '.markdown', '.html', '.htm', '.zip']
const MAX_FILES = 50
const PREVIEW_FILES = 3
const supported = (file) => BULK_EXTENSIONS.some((extension) => file.name.toLowerCase().endsWith(extension))

/**
 * Bulk tab (Figma 150:6152): several files or a ZIP archive, a file list and
 * the optional folder destination. The older URL / arXiv-ID list stays
 * available behind a small text link.
 */
export default function BulkInputZone({
  bulkMode,
  setBulkMode,
  bulkUrls,
  setBulkUrls,
  bulkFiles,
  setBulkFiles,
  disabled,
  filesOnly = false,
  folderField = null,
}) {
  const fileInputRef = useRef(null)
  const [showAll, setShowAll] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [emptySkipped, setEmptySkipped] = useState([])
  const problemsId = useId()

  // A 0-byte file can only fail; the server skips it too (QA B24).
  const addFiles = useCallback((files) => {
    const accepted = files.filter(supported)
    setEmptySkipped(accepted.filter((file) => file.size === 0).map((file) => file.name))
    setBulkFiles((previous) => [...previous, ...accepted.filter((file) => file.size > 0)].slice(0, MAX_FILES))
  }, [setBulkFiles])
  const handleDrop = useCallback((event) => {
    event.preventDefault()
    event.stopPropagation()
    setDragging(false)
    if (!disabled) addFiles(Array.from(event.dataTransfer?.files || []))
  }, [disabled, addFiles])
  const handleDragOver = useCallback((event) => {
    event.preventDefault()
    event.stopPropagation()
    setDragging(true)
  }, [])
  const removeFile = useCallback((index) => {
    setBulkFiles((previous) => previous.filter((_, i) => i !== index))
  }, [setBulkFiles])
  const choose = () => { if (!disabled) fileInputRef.current?.click() }

  const { sources, problems } = parseBulkSources(bulkUrls)
  const urlCount = sources.length
  const visible = showAll ? bulkFiles : bulkFiles.slice(0, PREVIEW_FILES)

  if (bulkMode === 'urls' && !filesOnly) {
    return (
      <div className="sv-bulk">
        <label className="sv-field">
          <span className="sv-field__label">URLs or arXiv IDs, one per line</span>
          <textarea className="sv-textarea sv-textarea--mono" value={bulkUrls} onChange={(event) => setBulkUrls(event.target.value)}
            placeholder={'Enter one URL or ArXiv ID per line:\n\n2401.12345\nhttps://arxiv.org/abs/2312.00001\n2309.12345v2\n...'}
            aria-invalid={problems.length > 0 || undefined} aria-describedby={problems.length > 0 ? problemsId : undefined}
            disabled={disabled} rows={6} />
        </label>
        {problems.length > 0 && (
          <ul id={problemsId} className="sv-input__error sv-bulk__problems" aria-label="Lines that cannot be checked">
            {problems.map(({ line, value, reason }) => <li key={line}>Line {line}: “{value}” – {reason}</li>)}
          </ul>
        )}
        <div className="sv-input__info">
          {urlCount > 0 && <span>{urlCount} paper{urlCount !== 1 ? 's' : ''} to check{urlCount > 1000 && ' (max 1000, will be truncated)'}</span>}
          <span className="sv-input__spacer" />
          <button type="button" className="no-hover-fx sv-link" disabled={disabled} onClick={() => setBulkMode('files')}>Upload files instead</button>
        </div>
      </div>
    )
  }

  return (
    <div className="sv-bulk">
      <div className={'sv-dropzone sv-dropzone--bulk' + (dragging ? ' sv-dropzone--active' : '') + (disabled ? ' sv-dropzone--disabled' : '')}
        onDrop={handleDrop} onDragOver={handleDragOver} onDragLeave={() => setDragging(false)} onClick={choose}>
        <input ref={fileInputRef} type="file" multiple accept={BULK_EXTENSIONS.join(',')} className="sv-visually-hidden"
          tabIndex={-1} aria-hidden="true" disabled={disabled}
          onChange={(event) => { addFiles(Array.from(event.target.files || [])); event.target.value = '' }} />
        <LayersIcon size={28} className="sv-dropzone__icon" />
        <div className="sv-dropzone__text">
          <span className="sv-dropzone__title">Drag several files or a ZIP archive here</span>
          <span className="sv-dropzone__hint">
            or <button type="button" className="no-hover-fx sv-link" disabled={disabled} onClick={(event) => { event.stopPropagation(); choose() }}>choose from your computer</button>
            {' · up to 1,000 files'}
          </span>
        </div>
      </div>

      {bulkFiles.length > 0 && (
        <div className="sv-bulk__files">
          <p className="sv-bulk__count">{bulkFiles.length} {bulkFiles.length === 1 ? 'file' : 'files'} ready</p>
          <ul aria-label="Files ready to check">
            {visible.map((file, index) => (
              <li key={file.name + '-' + index} className="sv-bulk__file">
                <DocumentIcon size={15} />
                <span className="sv-bulk__name">{file.name}</span>
                <span className="sv-bulk__size">{formatFileSize(file.size)}</span>
                <button type="button" className="no-hover-fx sv-icon-button" aria-label={'Remove ' + file.name} disabled={disabled} onClick={() => removeFile(index)}>
                  <CloseIcon size={14} />
                </button>
              </li>
            ))}
          </ul>
          {bulkFiles.length > PREVIEW_FILES && (
            <button type="button" className="no-hover-fx sv-link sv-bulk__more" onClick={() => setShowAll((value) => !value)}>
              {showAll ? 'Show fewer files' : 'Show all ' + bulkFiles.length + ' files'}
            </button>
          )}
        </div>
      )}
      {emptySkipped.length > 0 && (
        <p className="sv-bulk__count" role="status">
          {'Skipped ' + emptySkipped.length + (emptySkipped.length === 1 ? ' empty file: ' : ' empty files: ') + emptySkipped.join(', ')}
        </p>
      )}
      {folderField}
      {!filesOnly && (
        <button type="button" className="no-hover-fx sv-link sv-bulk__alt" disabled={disabled} onClick={() => setBulkMode('urls')}>Enter URLs or arXiv IDs instead</button>
      )}
    </div>
  )
}
