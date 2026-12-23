import { useEffect, useState } from 'react'
import { previewCheckLibraryRemoval, removeCheckFromLibrary } from '../../utils/api'
import StartDialog from '../Start/StartDialog'
import { checkRemovalNotice, checkRemovalPreview, skippedLegacyRows } from './libraryModel'

const failure = (error, fallback) => typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : fallback
const isStrongETag = (value) => typeof value === 'string' && /^"[^"]*"$/.test(value)

/** Confirms taking the references of one check out of the shared library, with the numbers the server expects. */
export default function RemoveCheckReferencesDialog({ checkId, title, onClose, onRemoved, onStale }) {
  const [preview, setPreview] = useState(null)
  const [previewRevision, setPreviewRevision] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let stale = false
    previewCheckLibraryRemoval(checkId)
      .then(({ data, headers }) => {
        if (stale) return
        const etag = headers?.etag
        setPreview(isStrongETag(etag) ? { counts: data, etag } : {
          counts: data, error: 'This preview could not be confirmed. Close this dialog and try again.',
        })
      })
      .catch(problem => {
        if (!stale) setPreview({ error: failure(problem, 'The library could not be read. Close this dialog and try again.') })
      })
    return () => { stale = true }
  }, [checkId, previewRevision])

  const counts = preview?.counts
  const found = !!counts && counts.removed + counts.kept > 0
  const canSubmit = found && !!preview.etag

  const remove = async () => {
    if (!canSubmit || busy) return
    setBusy(true)
    setError('')
    try {
      const { data } = await removeCheckFromLibrary(checkId, preview.etag)
      onRemoved(checkRemovalNotice(data, title))
    } catch (problem) {
      if (problem?.response?.status === 412) {
        setPreview(null)
        setError('The library changed. Review the new preview and confirm again.')
        setPreviewRevision(revision => revision + 1)
        onStale()
      } else {
        setError(failure(problem, 'The references could not be removed. Please try again.'))
      }
      setBusy(false)
    }
  }

  return (
    <StartDialog title="Remove references from library" submitLabel="Remove from library" danger busy={busy} error={preview?.error || error}
      canSubmit={canSubmit} onClose={onClose} onSubmit={remove}>
      <p>Remove the references of “{title}” from the reference library?</p>
      {!preview && <p role="status">Looking up the references of this check…</p>}
      {counts && <p>{checkRemovalPreview(counts)}</p>}
      {counts?.skipped > 0 && <p>{skippedLegacyRows(counts.skipped)}</p>}
      {found && <p>The check itself stays as it is. “Add references from earlier checks” in the library brings its references back.</p>}
    </StartDialog>
  )
}
