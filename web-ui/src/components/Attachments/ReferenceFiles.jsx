import { Fragment } from 'react'
import { checkAttachmentUrl } from '../../utils/api'
import { formatFileSize } from '../../utils/formatters'
import { DocumentIcon } from '../Shell/ShellIcons'
import { NotUsedYet } from './AttachmentDialog'
import './Attachments.scss'

/** Files that belong to the selected reference; nothing without one. */
export default function ReferenceFiles({ checkId, files, row }) {
  const own = row?.raw.ref_uid ? (files ?? []).filter(file => file.reference === row.raw.ref_uid) : []
  if (!own.length) return null
  return (
    <section className="sv-reffile" aria-label={'Reference files of ' + row.label.grid}>
      <h2 className="sv-label">{(own.length === 1 ? 'Reference file' : 'Reference files') + ' · ' + row.label.grid}</h2>
      {own.map(file => (
        <div key={file.id} className="sv-reffile__file">
          <DocumentIcon size={20} />
          <div>
            <p className="sv-reffile__name">{file.name.split('_').map((part, index) => <Fragment key={index}>{index > 0 && <>_<wbr /></>}{part}</Fragment>)}</p>
            <p className="sv-reffile__meta">{file.type + ' · ' + formatFileSize(file.size)}</p>
            <p className="sv-reffile__links">
              {file.type === 'PDF' && <a className="sv-dlink" href={checkAttachmentUrl(checkId, file.id)} target="_blank" rel="noopener noreferrer" aria-label={'Open ' + file.name}>Open</a>}
              <a className="sv-dlink" href={checkAttachmentUrl(checkId, file.id, { download: true })} download={file.name} aria-label={'Download ' + file.name}>Download</a>
            </p>
          </div>
        </div>
      ))}
      <NotUsedYet />
    </section>
  )
}
