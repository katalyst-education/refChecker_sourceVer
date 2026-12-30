import { useLayoutEffect, useRef, useState } from 'react'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { referenceSearchKey, useReferenceSearchStore } from '../../stores/useReferenceSearchStore'
import { getReferenceSearch } from '../../utils/api'

const CHECK_FAILED = 'The reference could not be checked.'
const UNCONFIRMED = 'Could not confirm that your changes were saved.'

const authorNames = authors => (Array.isArray(authors) ? authors : authors ? [authors] : [])
  .map(author => typeof author === 'string' ? author : author?.name || [author?.givenName, author?.familyName].filter(Boolean).join(' '))
  .filter(Boolean)

const initialDraft = cited => ({
  title: cited.title || '', authors: authorNames(cited.authors).join('; '), year: String(cited.year ?? ''),
  venue: cited.venue || cited.journal || '', doi: cited.doi || '',
})

const overridesFor = draft => ({
  title: draft.title.trim(), venue: draft.venue.trim(), doi: draft.doi.trim(),
  authors: draft.authors.split(';').map(name => name.trim()).filter(Boolean), year: draft.year.trim() || null,
})

const matchesOperation = (operation, accepted) => operation?.operation_id === accepted.operation_id &&
  operation.check_id === accepted.check_id && operation.reference_key === accepted.reference_key

/** Own the draft above both responsive slots; only the form DOM is remounted. */
export default function useReferenceEditor({ checkId, row, refs }) {
  const [editing, setEditing] = useState(null)
  const formRef = useRef(null)
  if (editing && editing.session.rowId !== row?.id) setEditing(null)
  const session = editing?.session
  const accepted = editing?.accepted
  const operation = useReferenceSearchStore(state => accepted
    ? state.operations[referenceSearchKey(accepted.check_id, accepted.reference_key)] : undefined)

  useLayoutEffect(() => {
    if (!accepted) return
    let active = true
    const finish = (error) => {
      if (!active) return
      if (!error && (document.activeElement === document.body || formRef.current?.contains(document.activeElement))) {
        session.anchor.current?.focus()
      }
      setEditing(current => current?.session !== session ? current : error
        ? { ...current, busy: false, accepted: null, error } : null)
    }
    const settle = result => {
      if (!matchesOperation(result, accepted)) return false
      if (result.status === 'completed') finish(result.reference ? '' : UNCONFIRMED)
      else if (result.status === 'error' || result.status === 'cancelled') finish(result.error_message || CHECK_FAILED)
      else return false
      return true
    }

    if (matchesOperation(operation, accepted)) {
      settle(operation)
    } else {
      // The progress store keeps one job per row. If a later job displaced
      // ours, look up our persisted result, never use that job's outcome.
      getReferenceSearch(accepted.operation_id).then(async ({ data }) => {
        if (!active) return
        if (matchesOperation(data, accepted) && data.status === 'completed' && data.reference) {
          // Don't apply an older job's row over a newer result. Fetch the
          // latest check, since the store couldn't apply our completion.
          const history = useHistoryStore.getState()
          if (history.selectedCheckId === accepted.check_id) {
            await history.selectCheck(accepted.check_id, { force: true }).catch(() => undefined)
          }
        }
        if (!settle(data)) finish(UNCONFIRMED)
      }).catch(() => finish(UNCONFIRMED))
    }
    return () => { active = false }
  }, [accepted, operation, session])

  const open = (target, anchor) => setEditing(current => current?.session.rowId === target.id ? current : {
    session: { rowId: target.id, anchor }, draft: initialDraft(target.raw.cited_metadata || target.raw),
    busy: false, accepted: null, error: '',
  })
  const close = () => {
    session?.anchor.current?.focus()
    setEditing(null)
  }
  const update = (name, value) => setEditing(current => current?.session !== session || current.busy
    ? current : { ...current, draft: { ...current.draft, [name]: value } })

  const rowOperation = row && editing ? refs.getReferenceSearchOperation?.(row.raw, row.position) : null
  const verifying = !!(row && editing && (refs.isReverifying(row.id) ||
    ['queued', 'running', 'cancelling'].includes(rowOperation?.status)))
  const save = async () => {
    if (!editing || !row || editing.busy || verifying) return
    const updateSave = patch => setEditing(current => current?.session === session ? { ...current, ...patch } : current)
    updateSave({ busy: true, error: '' })
    try {
      const result = await refs.handleEditMetadata(row.raw, row.position, overridesFor(editing.draft), { throwOnError: true })
      if (result?.created === false) throw new Error('This reference is already being checked. Try saving again once it finishes.')
      if (result?.created !== true || !result.operation_id || result.check_id !== checkId || !result.reference_key
        || (row.raw.ref_uid && result.reference_key !== 'uid:' + row.raw.ref_uid)) throw new Error(UNCONFIRMED)
      updateSave({ accepted: result })
    } catch (failure) {
      const detail = failure?.response?.data?.detail
      updateSave({ busy: false, error: typeof detail === 'string' ? detail : failure?.message || CHECK_FAILED })
    }
  }

  return { editing, open, close, clear: () => setEditing(null), update, verifying, save, formRef }
}
