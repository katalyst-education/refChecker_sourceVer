import { useEffect, useMemo, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useCheckStore } from '../../stores/useCheckStore'
import { useStyleStore } from '../../stores/useStyleStore'
import { useAuthStore } from '../../stores/useAuthStore'
import { useDatabaseHealthStore } from '../../stores/useDatabaseHealthStore'
import { sourceCountText, summarizeHealth } from '../../utils/databaseHealth'
import * as api from '../../utils/api'
import { logger } from '../../utils/logger'
import RemoveCheckReferencesDialog from '../Library/RemoveCheckReferencesDialog'
import { canDeleteLibraryReferences } from '../Library/libraryModel'
import ShareModal from '../Modals/ShareModal'
import RecentCheckRow from './RecentCheckRow'
import StartDialog from './StartDialog'
import { StatusLegend } from './StatusStrip'
import { describeCheck, groupHistory, summarizeBatch, summarizeCheck } from './checkSummary'
import { DocumentTasksIcon } from './StartIcons'

// Raised by an action with a text that is already written for the reader.
class ActionProblem extends Error {}
const failure = (error, fallback) => error instanceof ActionProblem ? error.message
  : typeof error?.response?.data?.detail === 'string' ? error.response.data.detail : fallback
const documents = (count, kind = '') => count + ' ' + kind + (count === 1 ? 'document' : 'documents')
// Check ids one folder request accepts (backend MAX_MOVE_IDS).
const MOVE_REQUEST_LIMIT = 100
const checkTitle = (item) => item.custom_label || item.paper_title || 'Untitled check'

/**
 * Recent checks in the start page's main area (replaces the history sidebar):
 * status rows with a reference strip, overflow actions, legend and empty state.
 */
export default function RecentChecks({ onOpenCheck }) {
  const { history, isLoading, error, selectedCheckId, selectedCheck } = useHistoryStore(useShallow(state => ({
    history: state.history, isLoading: state.isLoading, error: state.error,
    selectedCheckId: state.selectedCheckId, selectedCheck: state.selectedCheck,
  })))
  const live = useCheckStore(useShallow(state => ({
    currentCheckId: state.currentCheckId, status: state.status, references: state.references, stats: state.stats, sessionId: state.sessionId,
  })))
  const style = useStyleStore(state => state.format)
  const canDeleteFromLibrary = useAuthStore(canDeleteLibraryReferences)
  // Same numbers and wording as the availability drawer ("x of y active sources available").
  const databaseCount = useDatabaseHealthStore(state => {
    const { active, available } = summarizeHealth(state.providers || [])
    return active.length ? sourceCountText(available, active.length, 'available') : null
  })
  const [menu, setMenu] = useState(null)
  const [dialog, setDialog] = useState(null)
  const [share, setShare] = useState(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [now, setNow] = useState(() => Date.now())

  useEffect(() => {
    const clock = setInterval(() => setNow(Date.now()), 60000)
    return () => clearInterval(clock)
  }, [])

  const rows = useMemo(() => {
    const sources = { live, selectedCheckId, selectedCheck, style }
    return groupHistory(history).map(group => {
      if (group.type === 'single') {
        const summary = summarizeCheck(group.item, sources)
        return { ...group, title: checkTitle(group.item), source: group.item.source_type || 'file', timestamp: group.item.timestamp,
          summary, description: describeCheck(summary), checks: [group.item] }
      }
      const summary = summarizeBatch(group.items.map(item => summarizeCheck(item, sources)))
      const title = group.label || 'Batch of ' + group.items.length + (group.items.length === 1 ? ' document' : ' documents')
      return { ...group, title, source: 'batch', summary, description: describeCheck(summary, { batch: true }), checks: group.items }
    })
  }, [history, live, selectedCheckId, selectedCheck, style])

  const store = () => useHistoryStore.getState()
  const open = (row) => {
    onOpenCheck?.()
    if (row.type === 'batch') store().selectBatch(row.batchId)
    else store().selectCheck(row.item.id)
  }
  // An action may return its own notice, e.g. when it was only partly done.
  const perform = async (action, success, fallback) => {
    setBusy(true)
    try {
      const outcome = await action()
      setDialog(null)
      const result = outcome || (success && { tone: 'info', text: success })
      if (result) setNotice(result)
    } catch (failed) {
      logger.error('RecentChecks', fallback, failed)
      const text = failure(failed, fallback)
      if (dialog) setDialog(current => current && { ...current, error: text })
      else setNotice({ tone: 'error', text })
    } finally {
      setBusy(false)
    }
  }
  // Only completed checks can be filed. Recent checks hold the newest rows
  // only, so a batch is asked for all of its documents, as before deleting it.
  const movableChecks = async (row) => {
    let members = row.checks
    if (row.type === 'batch') {
      try {
        members = (await api.getBatch(row.batchId)).data?.checks || []
      } catch (failed) {
        logger.error('RecentChecks', 'Loading the batch before moving it failed', failed)
        throw new ActionProblem(failure(failed, 'The documents of this batch could not be loaded. Try again.'))
      }
    }
    const ids = members.filter(check => check.status === 'completed').map(check => check.id)
    if (!ids.length) throw new ActionProblem('Only completed checks can be moved to a folder.')
    return { ids, all: ids.length === members.length }
  }
  // Each request is all or nothing on the server; `moved` counts finished requests.
  const moveInParts = async (folderId, ids) => {
    let moved = 0
    try {
      for (; moved < ids.length; moved += MOVE_REQUEST_LIMIT) {
        await api.moveFolderChecks(folderId, ids.slice(moved, moved + MOVE_REQUEST_LIMIT))
      }
    } catch (failed) {
      logger.error('RecentChecks', 'Moving checks to a folder failed', failed)
      return { moved, failed }
    }
    return { moved: ids.length }
  }
  const movedNotice = (row, { ids, all }, folderName) => ({ tone: 'info', text: all
    ? 'Moved “' + row.title + '” to ' + folderName + '.'
    : 'Moved the ' + documents(ids.length, 'completed ') + ' of “' + row.title + '” to ' + folderName + '.' })
  const moveTo = (row, folder) => perform(async () => {
    const movable = await movableChecks(row)
    const { moved, failed } = await moveInParts(folder.id, movable.ids)
    if (!failed) return movedNotice(row, movable, folder.name)
    if (!moved) throw failed
    return { tone: 'error', text: 'Moved ' + moved + ' of ' + documents(movable.ids.length) + ' of “' + row.title + '” to ' + folder.name
      + '. The others could not be moved. Try again.' }
  }, null, 'The check could not be moved.')
  const recheck = (row) => perform(async () => {
    const { registerSession } = useCheckStore.getState()
    if (row.type === 'batch') {
      const { data } = await api.recheckBatch(row.batchId)
      for (const check of data?.checks || []) registerSession(check.session_id, check.check_id)
    } else {
      const { data } = await api.recheck(row.item.id)
      registerSession(data.session_id, data.check_id)
      const { paper_title, paper_source, source_type, llm_provider, llm_model } = row.item
      store().addToHistory({ id: data.check_id, paper_title, paper_source, source_type, llm_provider, llm_model, custom_label: null,
        session_id: data.session_id, status: 'in_progress', timestamp: new Date().toISOString(),
        total_refs: 0, errors_count: 0, warnings_count: 0, unverified_count: 0 })
    }
    await store().fetchHistory()
  }, 'Checking “' + row.title + '” again.', 'The check could not be started again.')
  const cancel = (row) => perform(async () => {
    if (row.type === 'batch') {
      await api.cancelBatch(row.batchId)
      await store().fetchHistory()
      return
    }
    const response = await api.cancelCheck(row.item.session_id)
    if (response?.data?.cancelled === false) {
      await store().fetchHistory()
      setNotice({ tone: 'info', text: 'This check already finished.' })
      return
    }
    store().updateHistoryProgress(row.item.id, { status: 'cancelled' })
    if (row.item.session_id === useCheckStore.getState().sessionId) useCheckStore.getState().cancelCheck()
    setNotice({ tone: 'info', text: 'Cancellation requested for “' + row.title + '”.' })
  }, null, 'The check could not be cancelled.')

  // Recent checks hold only the newest rows, so a batch row may know a part
  // of its documents. "Delete … and all N documents" needs the whole batch:
  // it is loaded before the user can confirm, and N is that number.
  const askDelete = (row) => {
    if (row.type !== 'batch') return setDialog({ type: 'delete', row })
    // The answer belongs to this dialog only: the same batch may be asked
    // again after closing, and the earlier answer must not fill the new dialog.
    const request = Symbol('batch documents')
    setDialog({ type: 'delete', row, members: null, request })
    const forThisDialog = (patch) => setDialog(current => (current?.request === request ? { ...current, ...patch } : current))
    api.getBatch(row.batchId).then(({ data }) => {
      const known = new Set((data?.checks || []).map(check => check.id))
      forThisDialog({ members: [...(data?.checks || []), ...row.checks.filter(check => !known.has(check.id))] })
    }).catch(failed => {
      logger.error('RecentChecks', 'Loading the batch before deleting it failed', failed)
      forThisDialog({ error: failure(failed, 'The documents of this batch could not be loaded. Close this dialog and try again.') })
    })
  }

  const submitDialog = () => {
    const { row } = dialog
    if (dialog.type === 'delete') {
      perform(async () => {
        if (row.type === 'batch') {
          const { members } = dialog
          // Cancel running children first, then delete them all (BatchGroup behaviour).
          if (members.some(check => check.status === 'in_progress')) {
            try { await api.cancelBatch(row.batchId) } catch (cancelError) { logger.warn?.('RecentChecks', 'cancelBatch before delete failed', cancelError) }
            await new Promise(resolve => setTimeout(resolve, 300))
          }
          // One failed delete must not keep the others from being deleted.
          const left = []
          for (const check of members) {
            try {
              await store().deleteCheck(check.id)
            } catch (deleteError) {
              logger.error('RecentChecks', 'A document of the batch could not be deleted', deleteError)
              left.push(check)
            }
          }
          if (left.length) {
            // The dialog stays open for what is left; a second attempt deletes only that.
            setDialog(current => current && { ...current, members: left, retry: true })
            throw new ActionProblem('Could not delete ' + left.length + ' of ' + documents(members.length) + '. Try again.')
          }
        } else {
          await store().deleteCheck(row.item.id)
        }
      }, 'Deleted “' + row.title + '”.', 'The check could not be deleted.')
    } else if (dialog.type === 'rename') {
      const name = dialog.name.trim()
      perform(async () => {
        if (row.type === 'batch') {
          await api.updateBatchLabel(row.batchId, name)
          await store().fetchHistory()
        } else {
          await store().updateLabel(row.item.id, name)
        }
      }, null, 'The check could not be renamed.')
    } else if (dialog.type === 'folder') {
      const name = dialog.name.trim()
      perform(async () => {
        // Asked first: a batch without completed documents creates no empty folder.
        const movable = await movableChecks(row)
        const { data } = await api.createFolder({ name, term: null, note: null })
        const { moved, failed } = await moveInParts(data.id, movable.ids)
        if (!failed) return movedNotice(row, movable, name)
        // The folder exists now: the dialog closes, so it is not created again.
        return { tone: 'error', text: 'Created the folder ' + name + ', but '
          + (moved ? 'moved only ' + moved + ' of ' + documents(movable.ids.length) + ' of “' + row.title + '” to it'
            : '“' + row.title + '” could not be moved to it') + '. Use Move to folder to try again.' }
      }, null, 'The folder could not be created.')
    }
  }

  const actionsFor = (row) => {
    const status = row.summary.status
    const movable = row.checks.some(check => check.status === 'completed')
    const terminal = status !== 'in_progress'
    return {
      open: () => open(row),
      move: {
        enabled: movable,
        reason: movable ? undefined : 'Only completed checks can be moved to a folder.',
        onMove: (folder) => moveTo(row, folder),
        onNewFolder: () => setDialog({ type: 'folder', row, name: '' }),
      },
      share: status === 'completed' ? () => setShare(row.type === 'batch' ? { batchId: row.batchId, title: row.title } : { checkId: row.item.id, title: row.title }) : null,
      recheck: terminal ? () => recheck(row) : null,
      rename: () => setDialog({ type: 'rename', row, name: row.type === 'batch' ? row.label || row.title : row.title }),
      cancel: !terminal && (row.type === 'batch' || row.item.session_id) ? () => cancel(row) : null,
      removeFromLibrary: canDeleteFromLibrary && terminal && row.type === 'single' ? () => setDialog({ type: 'library', row }) : null,
      delete: () => askDelete(row),
    }
  }

  const loading = isLoading && !rows.length
  return (
    <section className="sv-recent" aria-labelledby="sv-recent-heading">
      <div className="sv-recent__head">
        <h2 id="sv-recent-heading" className="sv-recent__heading">Recent checks</h2>
        {!!rows.length && <StatusLegend />}
      </div>
      <p className={'sv-recent__notice' + (notice?.tone === 'error' ? ' sv-recent__notice--error' : '')} role="status">{notice?.text}</p>
      {loading ? (
        <p className="sv-recent__message" role="status">Loading recent checks…</p>
      ) : error && !rows.length ? (
        <div className="sv-recent__message" role="alert">
          Recent checks could not be loaded. Make sure the server is running.{' '}
          <button type="button" className="no-hover-fx sv-link" onClick={() => store().fetchHistory()}>Try again</button>
        </div>
      ) : !rows.length ? (
        <div className="sv-empty">
          <span className="sv-empty__icon" aria-hidden="true"><DocumentTasksIcon size={26} /></span>
          <h3 className="sv-empty__title">No checks yet</h3>
          <p className="sv-empty__text">Upload a document above. Its references are checked against the configured databases{databaseCount ? ' (' + databaseCount + ')' : ''}, and the result appears here.</p>
        </div>
      ) : (
        <ul className="sv-recent__list">
          {rows.map(row => (
            <RecentCheckRow key={row.key} title={row.title} source={row.source} timestamp={row.timestamp} now={now}
              summary={row.summary} description={row.description} actions={actionsFor(row)}
              menuOpen={menu === row.key} onMenuOpenChange={(value) => setMenu(value ? row.key : null)} />
          ))}
        </ul>
      )}
      {dialog?.type === 'delete' && (
        <StartDialog title="Delete check" danger busy={busy} error={dialog.error} canSubmit={dialog.row.type !== 'batch' || !!dialog.members}
          onClose={() => setDialog(null)} onSubmit={submitDialog}>
          {dialog.row.type === 'batch' && !dialog.members
            ? !dialog.error && <p role="status">Loading the documents of this batch…</p>
            : dialog.retry
              ? <p>Delete the remaining {documents(dialog.members.length)} of “{dialog.row.title}” from SourceVerifier? This cannot be undone.</p>
              : <p>Delete “{dialog.row.title}”{dialog.row.type === 'batch' ? ' and all ' + documents(dialog.members.length) : ''} from SourceVerifier? This cannot be undone.</p>}
        </StartDialog>
      )}
      {(dialog?.type === 'rename' || dialog?.type === 'folder') && (
        <StartDialog title={dialog.type === 'rename' ? 'Rename check' : 'New folder'} submitLabel={dialog.type === 'rename' ? 'Rename' : 'Create and move'}
          busy={busy} error={dialog.error} canSubmit={!!dialog.name.trim()} onClose={() => setDialog(null)} onSubmit={submitDialog}>
          {dialog.type === 'folder' && <p>Create a private folder and move “{dialog.row.title}” into it. The check stays in Recent checks.</p>}
          <label className="sv-field">
            <span className="sv-field__label">{dialog.type === 'rename' ? 'Name' : 'Folder name'}</span>
            <input className="sv-field__input" autoFocus required maxLength={120} value={dialog.name}
              onChange={(event) => { const name = event.target.value; setDialog(current => ({ ...current, name })) }} />
          </label>
        </StartDialog>
      )}
      {dialog?.type === 'library' && (
        <RemoveCheckReferencesDialog checkId={dialog.row.item.id} title={dialog.row.title} onClose={() => setDialog(null)}
          onRemoved={(text) => { setDialog(null); setNotice({ tone: 'info', text }) }} />
      )}
      {share && <ShareModal checkId={share.checkId} batchId={share.batchId} title={share.title} onClose={() => setShare(null)} />}
    </section>
  )
}
