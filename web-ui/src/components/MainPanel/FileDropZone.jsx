import { useRef } from 'react'
import { formatFileSize } from '../../utils/formatters'
import { DocumentIcon } from '../Shell/ShellIcons'
import { UploadIcon } from '../Start/StartIcons'

export const SINGLE_FILE_ACCEPT = '.pdf,.txt,.tex,.latex,.bib,.bbl,.docx,.odt,.rtf,.md,.markdown,.html,.htm'

/**
 * Upload-file drop zone of the start page (Figma 47:699 §4). Clicking or
 * pressing Enter/Space opens the file picker; dropped files go to useFileUpload.
 */
export default function FileDropZone({
  file,
  isDragging,
  error,
  onDragEnter,
  onDragLeave,
  onDragOver,
  onDrop,
  onFileSelect,
  onClear,
  disabled,
}) {
  const inputRef = useRef(null)
  const choose = () => { if (!disabled) inputRef.current?.click() }

  return (
    <div>
      <div
        className={'sv-dropzone' + (isDragging ? ' sv-dropzone--active' : '') + (error ? ' sv-dropzone--error' : '') + (disabled ? ' sv-dropzone--disabled' : '')}
        onClick={choose}
        onDragEnter={onDragEnter}
        onDragLeave={onDragLeave}
        onDragOver={onDragOver}
        onDrop={onDrop}
      >
        <input ref={inputRef} type="file" onChange={onFileSelect} accept={SINGLE_FILE_ACCEPT} className="sv-visually-hidden"
          tabIndex={-1} aria-hidden="true" disabled={disabled} />
        {file ? (
          <>
            <DocumentIcon size={28} className="sv-dropzone__icon" />
            <div className="sv-dropzone__text">
              <span className="sv-dropzone__title">{file.name}</span>
              <span className="sv-dropzone__hint">
                {formatFileSize(file.size)}
                {!disabled && <>{' · '}<button type="button" className="no-hover-fx sv-link" onClick={(event) => { event.stopPropagation(); onClear() }}>Choose different file</button></>}
              </span>
            </div>
          </>
        ) : (
          <>
            <UploadIcon size={28} className="sv-dropzone__icon" />
            <div className="sv-dropzone__text">
              <span className="sv-dropzone__title">Drag files here</span>
              <span className="sv-dropzone__hint">
                or <button type="button" className="no-hover-fx sv-link" disabled={disabled} onClick={(event) => { event.stopPropagation(); choose() }}>choose from your computer</button>
                {' · Supported: PDF, DOCX, ODT, RTF, Markdown, HTML, LaTeX, BibTeX, TXT'}
              </span>
            </div>
          </>
        )}
      </div>
      {error && <p className="sv-input__error" role="alert">{error}</p>}
    </div>
  )
}
