import { useState } from 'react'
import { formatFileSize } from '../../utils/formatters'
import { draftReferenceFiles, totalSize } from '../../utils/referenceFiles'
import AttachmentDialog from './AttachmentDialog'
import { AttachmentIcon } from './AttachmentIcon'

/** "Reference files" line below the document of a new check. `draft` is the list that starts with it. */
export default function StartAttachments({ draft, onChange, disabled }) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refused, setRefused] = useState([])
  const add = async files => {
    setBusy(true)
    const { added, rejected } = await draftReferenceFiles(files, draft)
    onChange([...draft, ...added])
    setRefused(rejected)
    setBusy(false)
  }
  return (
    <section className="sv-attach-row" aria-label="Reference files">
      <AttachmentIcon size={20} />
      <div>
        <strong>{draft.length ? draft.length + (draft.length === 1 ? ' reference file' : ' reference files') + ' · ' + formatFileSize(totalSize(draft)) : 'Reference files (optional)'}</strong>
        <span>{draft.length ? 'Not used for verification yet.' : 'Attach the sources your document cites, as single files or a ZIP.'}</span>
      </div>
      <button type="button" className="no-hover-fx sv-button sv-button--tertiary" aria-haspopup="dialog" disabled={disabled} onClick={() => setOpen(true)}>{draft.length ? 'Manage files' : 'Attach files'}</button>
      {open && <AttachmentDialog files={draft} refused={refused} busy={busy} onAdd={add} onDismiss={() => setRefused([])}
        onRemove={file => onChange(draft.filter(item => item.id !== file.id))} onClose={() => { setOpen(false); setRefused([]) }} />}
    </section>
  )
}
