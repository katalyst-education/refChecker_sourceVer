import { useEffect, useRef, useState } from 'react'
import { previewCheckLibraryRemoval, removeCheckFromLibrary } from '../../utils/api'
import StartDialog from '../Start/StartDialog'
import { checkRemovalNotice, checkRemovalPreview } from './libraryModel'

const failure = (error, fallback) => typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : fallback

/** Confirms taking the references of one check out of the shared library, with the numbers the server expects. */
export default function RemoveCheckReferencesDialog({ checkId, title, onClose, onRemoved }) {
  const [counts, setCounts] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const opener = useRef(document.activeElement)

  // The page behind a modal dialog takes focus only once the dialog is gone.
  useEffect(() => () => opener.current?.focus(), [])
  useEffect(() => {
    let stale = false
    previewCheckLibraryRemoval(checkId)
      .then(({ data }) => { if (!stale) setCounts(data) })
      .catch(problem => { if (!stale) setError(failure(problem, 'The library could not be read. Close this dialog and try again.')) })
    return () => { stale = true }
  }, [checkId])

  const remove = async () => {
    setBusy(true)
    setError('')
    try {
      const { data } = await removeCheckFromLibrary(checkId)
      onRemoved(checkRemovalNotice(data, title))
    } catch (problem) {
      setError(failure(problem, 'The references could not be removed. Please try again.'))
      setBusy(false)
    }
  }

  const found = !!counts && counts.removed + counts.kept > 0
  return (
    <StartDialog title="Remove references from library" submitLabel="Remove from library" danger busy={busy} error={error}
      canSubmit={found} onClose={onClose} onSubmit={remove}>
      <p>Remove the references of “{title}” from the reference library?</p>
      {!counts && !error && <p role="status">Looking up the references of this check…</p>}
      {counts && <p>{checkRemovalPreview(counts)}</p>}
      {found && <p>The check itself stays as it is. “Add references from earlier checks” in the library brings its references back.</p>}
    </StartDialog>
  )
}
