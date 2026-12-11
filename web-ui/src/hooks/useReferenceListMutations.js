import { useState } from 'react'
import { useHistoryStore } from '../stores/useHistoryStore'
import { patchCompletedReference } from '../stores/useReferenceSearchStore'
import { createReferenceList, renameReferenceList, deleteReferenceList } from '../utils/api'

/**
 * Create, rename or delete a reference list of one check. Moved references are
 * patched into the stores; `onDone` receives the list to show afterwards
 * (null after a delete).
 */
export default function useReferenceListMutations(checkId) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const run = async (action, { list, name } = {}) => {
    setBusy(true)
    setError('')
    try {
      let response
      if (action === 'delete') response = await deleteReferenceList(checkId, list.id)
      else if (action === 'rename') response = await renameReferenceList(checkId, list.id, name.trim())
      else response = await createReferenceList(checkId, name.trim())
      const { lists, list: saved, references } = response.data
      for (const reference of references || []) {
        patchCompletedReference({
          check_id: checkId, reference_key: `uid:${reference.ref_uid}`,
        }, reference, { reviewMove: true })
      }
      useHistoryStore.getState().updateCheckReferenceLists(checkId, lists)
      return { ok: true, list: saved || null }
    } catch (e) {
      setError(e?.response?.data?.detail || 'The change to the reference list could not be saved.')
      return { ok: false }
    } finally {
      setBusy(false)
    }
  }

  return { busy, error, setError, run }
}
