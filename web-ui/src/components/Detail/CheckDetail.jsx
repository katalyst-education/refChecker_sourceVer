import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import useCancelCheck from '../../hooks/useCancelCheck'
import useCheckAttachments from '../../hooks/useCheckAttachments'
import useReferenceListMutations from '../../hooks/useReferenceListMutations'
import useReferenceReextraction from '../../hooks/useReferenceReextraction'
import { ReextractionFeedback } from '../MainPanel/ReferenceReextractionButton'
import ShareModal from '../Modals/ShareModal'
import StartDialog from '../Start/StartDialog'
import CheckAttachments from '../Attachments/CheckAttachments'
import ReferenceFiles from '../Attachments/ReferenceFiles'
import CheckTabs from './CheckTabs'
import ChatSummarize from './ChatSummarize'
import CitationViewerHost from './CitationViewerHost'
import DocumentView from './DocumentView'
import EditReferenceForm from './EditReferenceForm'
import InfoSheet from './InfoSheet'
import ListNamePopover from './ListNamePopover'
import MarginNote from './MarginNote'
import MoreViewsMenu from './MoreViewsMenu'
import RemovePopover from './RemovePopover'
import SidePanel from './SidePanel'
import TitleBar from './TitleBar'
import UndoToast from './UndoToast'
import DetailCard from './card/DetailCard'
import { referenceLabel } from '../../utils/correctionFields'
import { isTypedReferenceRowIdentity } from '../../utils/referenceIdentity'
import { buildDetailRows, countStatuses, matchesView, removedContextRow, startPhaseText } from './detailModel'
import Paper from './paper/Paper'
import { SelectedCitationContexts } from './paper/PaperBody'
import { ListBar } from './paper/PaperBars'
import useDetailActions from './useDetailActions'
import useReferenceEditor from './useReferenceEditor'
import { ArrowLeftIcon } from './DetailIcons'
import LegacyReferenceDetails from './LegacyReferenceDetails'
import './Detail.scss'

const NARROW = '(width < 1100px)'

function useNarrow() {
  const query = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(NARROW) : null
  const [narrow, setNarrow] = useState(() => !!query?.matches)
  useEffect(() => {
    if (!query) return undefined
    const onChange = () => setNarrow(query.matches)
    query.addEventListener?.('change', onChange)
    return () => query.removeEventListener?.('change', onChange)
  }, [query])
  return narrow
}

const anchoringHolds = new WeakMap()
/**
 * Pause native scroll anchoring while a held row is restored by hand, so the
 * browser does not correct the same shift a second time. Released after the
 * next frames; overlapping holds keep it paused until the last one ends.
 */
function suspendScrollAnchoring(pane) {
  const token = {}
  if (!anchoringHolds.has(pane)) anchoringHolds.set(pane, { previous: pane.style.overflowAnchor })
  anchoringHolds.get(pane).token = token
  pane.style.overflowAnchor = 'none'
  const release = () => {
    const hold = anchoringHolds.get(pane)
    if (hold?.token !== token) return
    pane.style.overflowAnchor = hold.previous
    anchoringHolds.delete(pane)
  }
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => requestAnimationFrame(release))
  else setTimeout(release, 32)
}

const ALT_VIEWS = { corrections: 'Corrections overview', document: 'Original document', classic: 'Classic reference list', details: 'Check details' }

/**
 * Check-detail page (Figma 77:3465 ff., detail-spec): title bar with tabs,
 * document view with paper, reference card and side panel, the Chat &
 * summarize tab, list tabs, remove/undo and sharing. Views the frames do not
 * draw stay reachable through the "More views" menu (\`legacy\`).
 */
export default function CheckDetail({ checkId, references, stats, isComplete, inProgress, lists, fileName,
  sourceType, paperSource, canReviewDocument, notices, legacy, loading = false, statusMessage = '', status = null, failureClass = null }) {
  const format = useStyleStore(s => s.format)
  const phase = inProgress ? startPhaseText(statusMessage) : null
  const canMove = checkId > 0 && isComplete && lists.length > 0
  const { refs, corrections, forRow, remove, canDeleteFromLibrary } = useDetailActions({ checkId, format, canMove })
  const rows = useMemo(() => buildDetailRows(references, { format, decisions: corrections.decisions, isComplete, inProgress }),
    [references, format, corrections.decisions, isComplete, inProgress])
  const counts = useMemo(() => countStatuses(rows), [rows])
  const narrow = useNarrow()
  // Which file belongs to which reference depends on the list, and is open until the check has finished.
  // A removed row goes away before the server knows; the removed references come from the server.
  const attachments = useCheckAttachments(checkId, useMemo(() => (inProgress ? 'running'
    : JSON.stringify([isComplete, refs.removedRefs.map(({ ref_uid }) => ref_uid), rows.map(({ raw, ref }) => [raw.ref_uid, ref.title, ref.authors, ref.year, ref.doi, ref.cited_url])])), [inProgress, isComplete, refs.removedRefs, rows]))
  const [tab, setTab] = useState('references')
  const [filter, setFilter] = useState(null)
  const [selectedId, setSelectedId] = useState(null)
  // Removed reference whose citations the body excerpt shows (stash key). It is
  // chosen only in the "Removed references" disclosure, independent of the
  // status filter and list tab, and is cleared by any other selection.
  const [removedKey, setRemovedKey] = useState(null)
  const [focusRequest, requestFocus] = useState(0)
  // Opening a saved check shows its first reference ([1]) with the card and
  // the highlighted context. Decided once, when the first results arrive
  // (CheckDetail is keyed by check id, so every check decides afresh): an
  // explicit selection wins, a closed card stays closed, and a check that is
  // still running keeps its margin note and progress (§16) instead.
  const [initialPending, setInitialPending] = useState(true)
  // The opening selection is not the reader's: it neither scrolls nor focuses.
  const [quietId, setQuietId] = useState(null)
  const [sheetOpen, setSheetOpen] = useState(false)
  const [entryPopover, setEntryPopover] = useState(null)
  const [toast, setToast] = useState(null)
  const [shareOpen, setShareOpen] = useState(false)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [altView, setAltView] = useState(null)
  const [expandAll, setExpandAll] = useState(false)
  const [listAction, setListAction] = useState(null)
  const entryRefs = useRef({})
  const squareRefs = useRef({})
  // Where the open card came from: 'grid' returns focus to its square on close.
  const cardOrigin = useRef(null)
  const removedContextRef = useRef(null)
  const heldRow = useRef(null)
  const heldSelection = useRef(null)
  const focusFromExcerpt = useRef(false)
  const revealedId = useRef(null)
  const sheetTrigger = useRef(null)
  const moreButtonRef = useRef(null)
  const backButtonRef = useRef(null)
  useEffect(() => {
    if (altView) backButtonRef.current?.focus()
  }, [altView])
  const renameRef = useRef(null)
  const deleteRef = useRef(null)
  const listMutations = useReferenceListMutations(checkId)
  const reextraction = useReferenceReextraction({ checkId, references, finished: isComplete })
  const { canCancel, cancel, cancelFailed } = useCancelCheck()

  const listId = tab.startsWith('list:') ? tab.slice(5) : null
  const activeList = listId ? lists.find(list => list.id === listId) : null
  const view = { listId: activeList ? listId : null, status: filter }
  const editorRow = rows.find(row => row.id === selectedId)
  const editor = useReferenceEditor({ checkId, row: altView || tab === 'chat' || inProgress ? null : editorRow, refs })
  // A fresh worker result can change status/list without the reader changing
  // selection. Keep the editor (and its eventual card) visible in that case.
  if (editor.editing && editorRow) {
    if (filter && filter !== editorRow.status) setFilter(null)
    if (activeList && listId !== editorRow.listId) setTab('references')
  }
  // Keep original and Undo decision change the status of the open reference.
  // Its card, and the focus inside it, must not vanish under a status filter.
  // Only a card that was shown under this filter releases it: a filter the
  // reader chose while the answer was pending has hidden the card and stays.
  const selectedVerdict = editorRow?.ref?.user_verdict?.status ?? null
  const selectedStatus = editorRow?.status ?? null
  const [shownVerdict, setShownVerdict] = useState({ id: selectedId, verdict: selectedVerdict, status: selectedStatus })
  if (shownVerdict.id !== selectedId || shownVerdict.verdict !== selectedVerdict || shownVerdict.status !== selectedStatus) {
    setShownVerdict({ id: selectedId, verdict: selectedVerdict, status: selectedStatus })
    const decided = shownVerdict.id === selectedId && shownVerdict.verdict !== selectedVerdict
    if (decided && editorRow && filter && filter === shownVerdict.status && filter !== selectedStatus) setFilter(null)
  }
  const viewRows = rows.filter(row => matchesView(row, view))
  const selectedRow = viewRows.find(row => row.id === selectedId) || null
  if (initialPending && (inProgress || rows.length > 0)) {
    setInitialPending(false)
    if (!inProgress && selectedId == null && removedKey == null) {
      setSelectedId(rows[0].id)
      setQuietId(rows[0].id)
    }
  }
  const noteRow = !selectedRow && inProgress
    ? viewRows.find(row => (row.status === 'warning' || row.status === 'error') && forRow(row).canApply) : null

  const select = useCallback(id => {
    cardOrigin.current = null
    setRemovedKey(null)
    setQuietId(null)
    if (id === selectedId) return
    setSelectedId(id)
    setSheetOpen(false)
    setEntryPopover(null)
  }, [selectedId])

  // Opening or closing details can change the layout (e.g. the narrow inline slot).
  // Keep the reader's bibliography row in place.
  const holdRow = id => {
    const button = entryRefs.current[id]?.querySelector('.sv-entry__text')
    if (!button) return
    heldRow.current = { id, top: button.getBoundingClientRect().top }
    const pane = button.closest('main')
    if (pane) suspendScrollAnchoring(pane)
  }
  const selectEntry = id => {
    if (id !== selectedId) holdRow(id)
    select(id)
  }
  const selectFromExcerpt = id => {
    focusFromExcerpt.current = true
    select(id)
  }

  // Runs after every commit, before the selection effect below.
  useLayoutEffect(() => {
    const held = heldRow.current
    heldRow.current = null
    if (!held) return
    const button = entryRefs.current[held.id]?.querySelector('.sv-entry__text')
    const pane = button?.closest('main')
    if (pane) pane.scrollTop += button.getBoundingClientRect().top - held.top
    heldSelection.current = held.id
  })

  const visibleSelectedId = selectedRow?.id
  useLayoutEffect(() => {
    const held = heldSelection.current === visibleSelectedId
    heldSelection.current = null
    const shouldFocusEntry = focusFromExcerpt.current
    focusFromExcerpt.current = false
    if (!visibleSelectedId || visibleSelectedId === quietId || altView || tab === 'chat') return
    const button = entryRefs.current[visibleSelectedId]?.querySelector('.sv-entry__text')
    if (!button) return
    if (shouldFocusEntry) button.focus({ preventScroll: true })
    const pane = button.closest('main')
    const rect = button.getBoundingClientRect()
    const repeated = revealedId.current === visibleSelectedId
    revealedId.current = visibleSelectedId
    if (held) return
    const paneRect = pane?.getBoundingClientRect()
    const top = Math.max(0, paneRect?.top ?? 0)
    const bottom = Math.min(window.innerHeight, paneRect?.bottom ?? window.innerHeight)
    // Desktop stacks the citing passages above the card, which starts up to
    // min(230px, 30vh) above the row (DocumentView lead, .sv-entry__text scroll-margin).
    // A newly picked row needs that room above it, not just a visible edge.
    const lead = narrow || repeated ? 0 : Math.min(230, 0.3 * window.innerHeight)
    if (rect.bottom <= top || rect.top >= bottom || rect.top < top + lead) button.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [visibleSelectedId, quietId, altView, tab, focusRequest, narrow])

  // A citation highlight in the original document links back to its reference.
  useEffect(() => {
    const onFocus = event => {
      const refId = event.detail?.refId
      if (refId == null) return
      const identity = String(refId)
      const row = rows.find(item => item.id === identity)
        || (!isTypedReferenceRowIdentity(identity) && rows.find(item => String(item.ref.id ?? item.position) === identity))
      if (!row) return
      setAltView(null)
      setTab(current => (current.startsWith('list:') && current.slice(5) === row.listId ? current : 'references'))
      setFilter(current => (current && current !== row.status ? null : current))
      select(row.id)
      requestFocus(sequence => sequence + 1)
    }
    window.addEventListener('refchecker:focus-reference', onFocus)
    return () => window.removeEventListener('refchecker:focus-reference', onFocus)
  }, [rows, select])

  const squares = useMemo(() => {
    const list = rows.map(row => ({ key: row.id, label: row.label, row }))
    const removed = [...refs.removedRefs].sort((a, b) => (a._originalPosition ?? 0) - (b._originalPosition ?? 0))
    for (const snapshot of removed) {
      const at = Math.min(Math.max(0, snapshot._originalPosition ?? list.length), list.length)
      list.splice(at, 0, { key: snapshot._stashKey, removed: true, snapshot, label: referenceLabel(snapshot, at) })
    }
    return list
  }, [rows, refs.removedRefs])
  const removedCount = refs.removedRefs.length
  // A cancelled check without stored rows has nothing to count. Only a reported
  // total of 0 proves that the scan never reached the reference list.
  const cancelledEmpty = status === 'cancelled' && !rows.length && !removedCount
  const cancelledBeforeExtraction = cancelledEmpty && stats?.total_refs === 0
  const removedSquare = removedKey == null ? null : squares.find(square => square.removed && square.key === removedKey)
  const removedRow = removedSquare ? removedContextRow(removedSquare.snapshot, removedSquare.label) : null
  const showRemoved = useCallback(key => {
    setSelectedId(null)
    setSheetOpen(false)
    setEntryPopover(null)
    setRemovedKey(key)
  }, [])
  const removedRowId = removedRow?.id
  useLayoutEffect(() => {
    if (removedRowId && !altView && tab !== 'chat') removedContextRef.current?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [removedRowId, altView, tab])

  // The check's summary can report more references than its returned results.
  // Removed rows account for their own cells, not for unreturned results.
  const reportedTotal = stats.total_refs
  const available = rows.length
  const heading = reportedTotal > available + removedCount
    ? available + ' of ' + reportedTotal + ' references available'
    : (removedCount ? '' : 'All ') + available + (available === 1 ? ' reference' : ' references')
  const filterSummary = activeList || filter
    ? viewRows.length + ' of ' + available + ' available references ' + (activeList
      ? filter ? 'match the list and status filters' : 'are in this list'
      : 'match the status filter')
    : null

  const removeRow = async row => {
    const result = await remove(row)
    if (!result) return
    const { snapshot, libraryRemoved } = result
    setToast({ snapshot, label: row.label, libraryRemoved })
    setEntryPopover(current => current?.id === row.id ? null : current)
    setSelectedId(current => current === row.id ? null : current)
  }
  const restoreRemoved = async snapshot => {
    if (await refs.handleRestoreRef(snapshot)) {
      setRemovedKey(current => current === snapshot._stashKey ? null : current)
      setToast(current => current?.snapshot._stashKey === snapshot._stashKey ? null : current)
    }
  }

  const tools = checkId > 0 ? {
    onEdit: (row, anchor) => {
      setEntryPopover(null)
      setSheetOpen(false)
      editor.open(row, anchor)
    },
    onRemove: refs.canRemoveOrRestore && !editor.editing?.busy ? (row, anchor) => {
      editor.clear()
      setEntryPopover({ id: row.id, anchor })
    } : undefined,
  } : null
  const entryPopoverNode = selectedRow && entryPopover?.id === selectedRow.id && refs.canRemoveOrRestore && (
    <RemovePopover row={selectedRow} onRemove={removeRow} canDeleteFromLibrary={canDeleteFromLibrary}
      onClose={() => setEntryPopover(null)} returnFocus={entryPopover.anchor} />
  )

  // Closing the card returns focus to what opened it: the grid square or the
  // bibliography row. `focus: false` keeps focus where it is (Escape in the grid).
  const closeCard = ({ focus = true } = {}) => {
    const id = selectedRow.id
    if (focus) {
      const square = cardOrigin.current === 'grid' ? squareRefs.current[id] : null
      const entry = entryRefs.current[id]?.querySelector('.sv-entry__text')
      ;(square && !square.disabled ? square : entry)?.focus({ preventScroll: true })
    }
    cardOrigin.current = null
    holdRow(id)
    setSelectedId(null)
    setSheetOpen(false)
  }
  // Escape in the grid closes the topmost layer of the open reference: the
  // remove popover, then the info sheet, then the card. An open editor owns
  // its draft and is left alone.
  const dismissFromGrid = () => {
    if (!selectedRow || editor.editing) return false
    if (entryPopover) setEntryPopover(null)
    else if (sheetOpen) setSheetOpen(false)
    else closeCard({ focus: false })
    return true
  }

  const card = selectedRow && (editor.editing ? (
    <EditReferenceForm key={selectedRow.id} row={selectedRow} verifying={editor.verifying}
      draft={editor.editing.draft} error={editor.editing.error} busy={editor.editing.busy} formRef={editor.formRef}
      onChange={editor.update} onSave={editor.save} onClose={editor.close} />
  ) : (
    <DetailCard key={selectedRow.id} row={selectedRow} format={format} actions={forRow(selectedRow)} lists={lists}
      canSaveToList={canMove} sheetOpen={sheetOpen} onOpenSheet={event => {
        sheetTrigger.current = event.currentTarget
        setSheetOpen(true)
      }}
      onClose={() => closeCard()} />
  ))
  const referenceFiles = <ReferenceFiles checkId={checkId} files={attachments.files} row={selectedRow} />
  const details = card && (
    <div className="sv-detail-slot">
      <SelectedCitationContexts row={selectedRow} checkId={checkId} />
      {card}
      {narrow && referenceFiles}
    </div>
  )

  const listBar = activeList && (
    <>
      <ListBar list={activeList} count={viewRows.length} total={rows.length} renameRef={renameRef} deleteRef={deleteRef}
        onRename={() => { listMutations.setError(''); setListAction('rename') }}
        onDelete={() => { listMutations.setError(''); setListAction('delete') }} />
      {listAction && (
        <ListNamePopover action={listAction} list={activeList} busy={listMutations.busy} error={listMutations.error}
          className="sv-pop--listbar" returnFocus={listAction === 'rename' ? renameRef : deleteRef}
          onClose={() => setListAction(null)}
          onSubmit={async name => {
            const result = await listMutations.run(listAction, { list: activeList, name })
            if (!result.ok) return
            setListAction(null)
            if (listAction === 'delete') setTab('references')
          }} />
      )}
    </>
  )

  const documentView = (
    <DocumentView narrow={narrow} entryRefs={entryRefs} anchorId={(selectedRow || noteRow)?.id} cardKey={selectedRow ? selectedRow.id + ':' + selectedRow.status : noteRow?.id}
      paper={<Paper rows={viewRows} allRows={rows} view={view} selectedId={selectedRow?.id} onSelect={selectFromExcerpt} onSelectEntry={selectEntry} format={format}
        entryRefs={entryRefs} selectedContextRef={removedContextRef} tools={tools} inProgress={inProgress} phase={phase} checkStatus={status} cancelledBeforeExtraction={cancelledBeforeExtraction} failureClass={failureClass} emphasizedCitationId={noteRow?.id} removedRow={removedRow} expandAll={expandAll} onExpand={() => setExpandAll(true)}
        onClearFilter={() => setFilter(null)} listBar={listBar}
        popover={entryPopoverNode} inlineDetails={narrow ? details : null} />}
      card={narrow ? null : details}
      note={!narrow && noteRow ? <MarginNote row={noteRow} onOpen={select} /> : null}
      sidePanel={<SidePanel heading={heading + (removedCount ? ' · ' + removedCount + ' removed' : '')} filterSummary={filterSummary} squares={squares} selectedId={selectedRow?.id} counts={counts} filter={filter}
        squareRefs={squareRefs} onEscape={dismissFromGrid}
        dimmed={row => !matchesView(row, view)} onSelect={id => { select(id); cardOrigin.current = 'grid'; requestFocus(sequence => sequence + 1) }}
        onFilter={status => {
          if (status && status !== selectedRow?.status) editor.clear()
          setFilter(status)
        }} showNotChecked={inProgress || counts['not-checked'] > 0}
        removed={squares.filter(square => square.removed)} shownRemovedKey={removedRow ? removedKey : null} onShowRemoved={showRemoved}
        restoreBusy={!refs.canRemoveOrRestore || refs.globalBusy === '__restore__'} onRestore={restoreRemoved}
        files={narrow ? null : referenceFiles} />}
      sheet={sheetOpen && selectedRow && (
        <InfoSheet key={selectedRow.id} row={selectedRow} checkId={checkId} onClose={() => {
          setSheetOpen(false)
          sheetTrigger.current?.focus()
        }}
          details={<LegacyReferenceDetails row={selectedRow} refs={refs} lists={lists} canMove={canMove} isComplete={isComplete} inProgress={inProgress} total={rows.length} />} />
      )} />
  )

  const recheck = checkId > 0 ? {
    label: reextraction.active || reextraction.starting ? 'Re-checking open references…' : 'Re-check open references (' + reextraction.count + ')',
    disabled: !isComplete || reextraction.starting || reextraction.active || reextraction.recovering || !!reextraction.recoveryError || reextraction.count === 0,
    onClick: reextraction.start,
  } : null
  const moreViews = Object.entries(ALT_VIEWS)
    .filter(([key]) => (key !== 'document' || canReviewDocument) && legacy[key])
    .map(([key, label]) => ({ key, label }))

  return (
    <div className="sv-detail">
      <TitleBar fileName={fileName} total={rows.length} counts={counts} removed={removedCount} cancelled={status === 'cancelled'}
        cancelledBeforeExtraction={cancelledBeforeExtraction} cancelledWithoutResults={cancelledEmpty && !cancelledBeforeExtraction} inProgress={inProgress}
        progress={{ processed: stats.processed_refs || 0, total: stats.total_refs || rows.length, phase, provisional: rows.filter(row => row.provisional).length }}
        onBack={() => {
          const history = useHistoryStore.getState()
          history.ensureNewRefcheckItem?.()
          if (useCheckStore.getState().status !== 'checking') useCheckStore.getState().reset?.()
          history.selectCheck(-1)
        }}
        attachments={<CheckAttachments checkId={checkId} attachments={attachments} rows={rows} />}
        recheck={recheck} canCancel={canCancel} onCancelCheck={() => setConfirmCancel(true)} canShare={checkId > 0 && isComplete}
        onShare={() => setShareOpen(true)}
        more={moreViews.length > 0 && <MoreViewsMenu views={moreViews} onOpen={setAltView} button={moreButtonRef} />}
        tabs={<CheckTabs tab={altView ? null : tab} lists={checkId > 0 ? lists : []}
          countFor={id => rows.filter(row => row.listId === id).length}
          onTab={key => {
            if (key === tab && !altView) return
            setAltView(null); setTab(key); editor.clear(); setEntryPopover(null); setListAction(null)
          }}
          canCreateList={checkId > 0 && isComplete} listMutations={listMutations}
          onListCreated={list => { if (list) { editor.clear(); setTab('list:' + list.id) } }} />} />
      <div className="sv-detail__notices">
        {cancelFailed && <p role="alert">Could not confirm cancellation of this check. Check its current status before trying again.</p>}
        {notices}
        {checkId > 0 && <ReextractionFeedback state={reextraction} />}
      </div>
      {altView ? (
        <section className="sv-altview" aria-labelledby="sv-altview-title">
          <button ref={backButtonRef} type="button" className="no-hover-fx sv-title__back" onClick={() => {
            setAltView(null)
            moreButtonRef.current?.focus()
          }}>
            <ArrowLeftIcon size={14} /> Back to the document view
          </button>
          <h2 id="sv-altview-title" className="sv-altview__title">{ALT_VIEWS[altView]}</h2>
          {altView === 'classic' ? legacy.classic(activeList) : legacy[altView]}
        </section>
      ) : loading && rows.length === 0 ? (
        <p className="sv-detail__loading" role="status"><span className="sv-dspinner" aria-hidden="true" /> Loading references…</p>
      ) : tab === 'chat'
        ? <ChatSummarize checkId={checkId} rows={rows} counts={counts} />
        : documentView}
      {toast && <UndoToast label={toast.label} title={toast.snapshot.title} libraryRemoved={toast.libraryRemoved} busy={!refs.canRemoveOrRestore || refs.globalBusy === '__restore__'} onUndo={() => restoreRemoved(toast.snapshot)} onClose={() => setToast(null)} />}
      {confirmCancel && inProgress && (
        <StartDialog title="Cancel this check?" submitLabel="Cancel check" closeLabel="Keep checking" danger
          onClose={() => setConfirmCancel(false)} onSubmit={() => { setConfirmCancel(false); cancel() }}>
          <p>{'Results checked so far are kept. ' + counts['not-checked'] + (counts['not-checked'] === 1 ? ' reference' : ' references') + ' not checked yet will stay unchecked.'}</p>
        </StartDialog>
      )}
      {shareOpen && <ShareModal checkId={checkId} title={fileName} detailSummary={{ total: rows.length, counts }} onClose={() => setShareOpen(false)} />}
      {altView !== 'details' && <CitationViewerHost checkId={checkId} sourceType={sourceType} paperSource={paperSource} />}
    </div>
  )
}
