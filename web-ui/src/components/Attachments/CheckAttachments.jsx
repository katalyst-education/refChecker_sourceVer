import { useState } from 'react'
import { useRefusedReferenceFiles } from '../../stores/useRefusedReferenceFiles'
import DetailButton from '../Detail/DetailButton'
import StartDialog from '../Start/StartDialog'
import AttachmentDialog from './AttachmentDialog'
import { AttachmentIcon } from './AttachmentIcon'

/** "Reference files (N)" button of a check and its dialog. `attachments` comes from useCheckAttachments. */
export default function CheckAttachments({ checkId, attachments, rows }) {
  // Files refused while the check started are shown as soon as its page opens.
  const atStart = useRefusedReferenceFiles(state => state.byCheck[checkId])
  const dismissStart = useRefusedReferenceFiles(state => state.dismiss)
  const [open, setOpen] = useState(false)
  const [refused, setRefused] = useState([])
  const [removing, setRemoving] = useState(null)
  const { files, limits, busy, error, add, remove, assign } = attachments
  if (!files) return null
  const dismiss = () => {
    setRefused([])
    if (atStart) dismissStart(checkId)
  }
  return (
    <>
      <DetailButton kind="tertiary" size="lg" icon={AttachmentIcon} width={200} aria-haspopup="dialog" onClick={() => setOpen(true)}>{'Reference files (' + files.length + ')'}</DetailButton>
      {(open || atStart) && (
        <AttachmentDialog files={files} refused={atStart ?? refused} limits={limits} busy={busy} error={error}
          references={rows.filter(row => row.raw.ref_uid).map(row => ({ uid: row.raw.ref_uid, label: row.label.grid, title: row.ref.title || 'Untitled reference' }))}
          onAdd={async chosen => {
            dismiss()
            const answer = await add(chosen)
            if (answer?.rejected) setRefused(answer.rejected)
          }}
          onAssign={assign} onRemove={setRemoving} onDismiss={dismiss} onClose={() => { setOpen(false); dismiss() }}>
          {removing && (
            <StartDialog title="Remove reference file" submitLabel="Remove file" danger onClose={() => setRemoving(null)}
              onSubmit={() => { setRemoving(null); remove(removing) }}>
              <p>{'Remove “' + removing.name + '” from this check? The results of the check do not change.'}</p>
            </StartDialog>
          )}
        </AttachmentDialog>
      )}
    </>
  )
}
