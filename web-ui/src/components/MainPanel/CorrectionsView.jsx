import { useMemo, useState } from 'react'
import {
  CITATION_STYLES,
  CITATION_STYLE_DEFAULTS,
  exportReferenceAsStyle,
  downloadAsFile,
  filterIssuesForStyle,
  formatIssueLine,
  listCustomCitationStyles,
  saveCustomCitationStyle,
  deleteCustomCitationStyle,
} from '../../utils/formatters'
import {
  decideReferenceWarning,
  verifyReferenceInCheck,
} from '../../utils/api'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import useReferenceActions from '../../hooks/useReferenceActions'
import { SuggestAltPanel } from './ReferenceActionsBar'
import { wordDiff } from '../../utils/wordDiff'
import { useCheckStore } from '../../stores/useCheckStore'
import {
  citedReferenceShell,
  classifyCorrectionReference,
  hasActionableCorrection,
} from '../../utils/correctionUtils'
import { referenceRowIdentity, toApiReferenceId } from '../../utils/referenceIdentity'
import ReferenceSourceDetails from '../ReferenceCard/ReferenceSourceDetails'
import { getReviewList } from '../../utils/referenceStatus'
import { useSharedCorrectionState } from '../../stores/useCorrectionDecisionsStore'
import { correctionDisplayNumber, previewCorrection, reconcileCorrectionResponse, snapshotCorrectionFields } from '../../utils/correctionFields'

/**
 * Mirrors the chip ids exposed by the Summary panel above the tab.
 * Used only for per-row badges — the actual selected filter set lives
 * in useCheckStore.statusFilter so the Summary chips drive both tabs.
 */
const CATEGORY_META = {
  error:         { label: 'Errors',        color: 'var(--color-error, #ef4444)' },
  warning:       { label: 'Warnings',      color: 'var(--color-warning, #f59e0b)' },
  unverified:    { label: 'Unverified',    color: 'var(--color-text-secondary)' },
  suggestion:    { label: 'Suggestions',   color: 'var(--color-suggestion, #3b82f6)' },
}

function DiffSide({ ops, side, fontFamily }) {
  return (
    <pre
      className="text-xs whitespace-pre-wrap break-words m-0"
      style={{ fontFamily: fontFamily || 'inherit' }}
    >
      {ops.map((op, idx) => {
        if (op.type === 'eq') return <span key={idx}>{op.word + op.sep}</span>
        if (side === 'cited' && op.type === 'del') {
          return (
            <span key={idx} style={{
              color: 'var(--color-error, #ef4444)',
              textDecoration: 'line-through',
              backgroundColor: 'rgba(239,68,68,0.12)',
              padding: '0 1px',
              borderRadius: 2,
            }}>{op.word + op.sep}</span>
          )
        }
        if (side === 'corrected' && op.type === 'add') {
          return (
            <span key={idx} style={{
              color: 'var(--color-success, #22c55e)',
              fontWeight: 600,
              backgroundColor: 'rgba(34,197,94,0.12)',
              padding: '0 1px',
              borderRadius: 2,
            }}>{op.word + op.sep}</span>
          )
        }
        if ((side === 'cited' && op.type === 'add') || (side === 'corrected' && op.type === 'del')) {
          return null
        }
        return <span key={idx}>{op.word + op.sep}</span>
      })}
    </pre>
  )
}

const STYLE_EXT = {
  bibtex: { ext: 'bib', mime: 'application/x-bibtex' },
  plaintext: { ext: 'txt', mime: 'text/plain' },
  apa: { ext: 'txt', mime: 'text/plain' },
  mla: { ext: 'txt', mime: 'text/plain' },
  chicago: { ext: 'txt', mime: 'text/plain' },
  ieee: { ext: 'txt', mime: 'text/plain' },
  vancouver: { ext: 'txt', mime: 'text/plain' },
  bibitem: { ext: 'tex', mime: 'application/x-tex' },
}

/**
 * Font stack matched to each citation style's printed convention.
 *
 *   APA 7 / MLA 9 / Chicago / IEEE / Vancouver / plain text → serif
 *     (every major style guide prints in Times-class fonts; using a
 *     serif here lets the user preview what the citation will look
 *     like once it lands in their document.)
 *   BibTeX / \bibitem → monospace
 *     (both are source code, not running text; rendering them in a
 *     proportional font hides field alignment.)
 */
const STYLE_FONT = {
  bibtex:    "'SF Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace",
  bibitem:   "'SF Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace",
  apa:       "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
  mla:       "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
  chicago:   "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
  ieee:      "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
  vancouver: "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
  plaintext: "'Charter', 'Iowan Old Style', 'Palatino Linotype', Palatino, 'Times New Roman', Times, Georgia, serif",
}

// Locate the same logical reference without ever comparing one row's `id`
// against another row's `index`. Numeric ids and citation indices frequently
// overlap (for example id=14 on citation index=15), and coalescing the two
// identities caused a warning decision for one row to overwrite its neighbour.
const findReferencePosition = (list, target, fallbackPos = -1) => {
  const refs = Array.isArray(list) ? list : []
  if (target?.ref_uid != null && String(target.ref_uid) !== '') {
    const byUid = refs.findIndex(ref => String(ref?.ref_uid || '') === String(target.ref_uid))
    if (byUid >= 0) return byUid
  }
  if (target?.id != null && String(target.id) !== '') {
    const byId = refs.findIndex(item => item?.id != null && String(item.id) === String(target.id))
    if (byId >= 0) return byId
  }
  if (target?.index != null && String(target.index) !== '') {
    const byIndex = refs.findIndex(item => item?.index != null && String(item.index) === String(target.index))
    if (byIndex >= 0) return byIndex
  }
  const title = String(target?.title || '').trim().toLowerCase()
  if (title) {
    const hits = refs
      .map((item, pos) => ({ item, pos }))
      .filter(({ item }) => String(item?.title || '').trim().toLowerCase() === title)
    if (hits.length === 1) return hits[0].pos
  }
  return fallbackPos >= 0 && fallbackPos < refs.length ? fallbackPos : -1
}

export default function CorrectionsView({ references, isCheckComplete = false, focusReferenceKey = null }) {
  const focused = focusReferenceKey != null
  const format = useStyleStore(s => s.format)
  const setFormat = useStyleStore(s => s.setFormat)
  const styleOptions = useStyleStore(s => s.styleOptions)
  const setStyleOptions = useStyleStore(s => s.setStyleOptions)
  const [copiedKey, setCopiedKey] = useState(null)
  const [showDiff, setShowDiff] = useState(true)

  // Citation-style overrides + custom-style builder.
  const [showStyleCustomize, setShowStyleCustomize] = useState(false)
  const [customStyles, setCustomStyles] = useState(() => listCustomCitationStyles())
  const [newCustomStyle, setNewCustomStyle] = useState({ id: '', label: '', template: '{authors} ({year}). {title}. {venue}. {url}' })

  const refreshCustom = () => setCustomStyles(listCustomCitationStyles())
  const handleSaveCustomStyle = () => {
    const id = (newCustomStyle.id || newCustomStyle.label || '').trim().toLowerCase().replace(/[^a-z0-9_-]+/g, '-')
    if (!id || !newCustomStyle.template.trim()) {
      alert('Custom style needs a name and a template')
      return
    }
    saveCustomCitationStyle({ id, label: newCustomStyle.label || id, template: newCustomStyle.template })
    setNewCustomStyle({ id: '', label: '', template: '{authors} ({year}). {title}. {venue}. {url}' })
    refreshCustom()
  }
  const handleDeleteCustomStyle = (id) => {
    if (!window.confirm(`Delete custom style "${id}"?`)) return
    deleteCustomCitationStyle(id)
    refreshCustom()
  }
  const effectiveOptions = useMemo(() => {
    const styleDefaults = CITATION_STYLE_DEFAULTS[format] || {}
    return {
      max_authors: styleOptions.max_authors ?? styleDefaults.max_authors,
      et_al_threshold: styleOptions.et_al_threshold ?? styleDefaults.et_al_threshold,
      include_url: styleOptions.include_url ?? styleDefaults.include_url,
    }
  }, [format, styleOptions])
  const styleDefaults = CITATION_STYLE_DEFAULTS[format] || {}

  // Per-reference decision state: keyed by ref id (or fallback "ref-N").
  //   { status: 'applied' | 'rejected' | 'edited', text?: string }
  // text is only set when the user explicitly edited the correction.
  const [editingKey, setEditingKey] = useState(null)
  const [editBuffer, setEditBuffer] = useState('')
  // Original cited fields supply the Restore request; the store's full
  // _pre_correction snapshot also keeps undo available across tab changes.
  const [correctionErrors, setCorrectionErrors] = useState({})

  // Add / Remove / Suggest server actions — delegate to the same hook
  // the References tab uses. This gives the Corrections view the same
  // optimistic checkStore updates (so HealthBadge moves immediately),
  // the Undo stash for removed refs, and per-row busy state. Before
  // this, Remove fired a server delete and a reload but skipped the
  // optimistic update, so the badge stayed stale until the user
  // navigated away and back; Undo didn't exist at all here.
  const {
    selectedCheckId,
    busyKey,
    globalBusy,
    showAdd,
    setShowAdd,
    newRef,
    setNewRef,
    handleAddRef,
    handleRemoveRef,
    removedRefs,
    handleRestoreRef,
    clearRemovedRefs,
    isRemoving,
    suggestFor,
    setSuggestFor,
    handleSuggestAlt,
    isSuggesting,
  } = useReferenceActions()
  const [decisions, setDecisions] = useSharedCorrectionState(selectedCheckId, 'decisions')
  const [originalSnapshots, setOriginalSnapshots] = useSharedCorrectionState(selectedCheckId, 'snapshots')
  const [correctionPending, setCorrectionPending] = useSharedCorrectionState(selectedCheckId, 'pending')

  const statusFilter = useCheckStore(s => s.statusFilter)
  const summaryActive = statusFilter.length > 0

  // Pre-filter each ref's errors/warnings against the user's selected
  // citation style — author-count "mismatches" that just reflect the
  // style's own et-al rules aren't real corrections (#19, #21). The
  // filtered refs then flow into classifyReference + the renderer so a
  // ref whose only "issue" was style-conforming et-al drops out of the
  // Corrections list entirely.
  const styleFilteredRefs = useMemo(() => {
    return (references || []).map(ref => {
      if (!ref) return ref
      const filteredErrors = filterIssuesForStyle(ref.errors, ref, format)
      const filteredWarnings = filterIssuesForStyle(ref.warnings, ref, format)
      if (
        filteredErrors === ref.errors &&
        filteredWarnings === ref.warnings
      ) {
        return ref
      }
      return { ...ref, errors: filteredErrors, warnings: filteredWarnings }
    })
  }, [references, format])

  const categorized = useMemo(() => {
    return (styleFilteredRefs || [])
      .map((ref, i) => {
        const k = referenceRowIdentity(ref, i)
        return {
          ref,
          tags: classifyCorrectionReference(ref, isCheckComplete),
          _decisionKey: k,
          position: i,
          _hasCorrection: hasActionableCorrection(ref, format, i, effectiveOptions),
        }
      })
      // Status issues remain available in References and Summary counts. The
      // Corrections tab only shows rows where the rendered suggestion actually
      // differs from the cited reference; otherwise Apply fix would be a no-op.
      // Keep the row visible if EITHER the ref still has flagged tags OR
      // the user has already recorded a decision (applied / edited /
      // rejected). Otherwise applying a fix made the row vanish — the
      // user lost the affordance to undo or re-edit, and the only signal
      // that the fix landed was the health badge moving. Surfacing
      // accepted rows lets the user reset them via the per-row "Don't
      // apply" / "Reset decisions" buttons or the new "↺ Restore" button.
      .filter(({ ref, tags, _decisionKey, _hasCorrection }) => (
        (tags.size > 0 && _hasCorrection) || !!decisions[_decisionKey] || (focused && !!ref?._pre_correction)
      ))
      .filter(({ ref }) => getReviewList(ref) === 'automated')
      .sort((a, b) => {
        const ai = typeof a.ref?.index === 'number' ? a.ref.index : 999999
        const bi = typeof b.ref?.index === 'number' ? b.ref.index : 999999
        return ai - bi
      })
  }, [styleFilteredRefs, isCheckComplete, decisions, format, effectiveOptions, focused])

  const filtered = useMemo(() => {
    if (focused) return categorized.filter(row => row._decisionKey === focusReferenceKey)
    if (!summaryActive) return categorized
    return categorized.filter(({ tags }) => {
      for (const t of tags) if (statusFilter.includes(t)) return true
      return false
    })
  }, [categorized, statusFilter, summaryActive, focused, focusReferenceKey])

  const keyFor = (ref, i) => referenceRowIdentity(ref, i)

  const renderCorrected = (ref, i) => {
    const k = keyFor(ref, i)
    const d = decisions[k]
    if (d?.status === 'edited' && typeof d.text === 'string') return d.text
    try { return exportReferenceAsStyle(ref, format, i, effectiveOptions) } catch { return '(could not render)' }
  }
  const renderCited = (ref, i) => {
    try { return exportReferenceAsStyle(citedReferenceShell(ref), format, i, effectiveOptions) } catch { return '' }
  }

  const setDecision = (k, payload) => {
    setDecisions(prev => {
      const next = { ...prev }
      if (payload === null) delete next[k]
      else next[k] = payload
      return next
    })
  }

  // Snapshot the ref's pre-fix metadata so the "↺ Restore" button can
  // roll it back. Idempotent — the first snapshot wins, so re-applying
  // a fix doesn't overwrite the original cited values.
  const snapshotIfMissing = (k, ref) => {
    setOriginalSnapshots(prev => {
      if (prev[k]) return prev
      return {
        ...prev,
        [k]: snapshotCorrectionFields(ref.cited_metadata || ref, true),
      }
    })
  }

  const commitCorrectionResponse = (ref, updated, restoring = false) => {
    const checkStore = useCheckStore.getState()
    const currentRefs = checkStore.references || []
    const currentPos = findReferencePosition(currentRefs, ref)
    const withUndo = previous => reconcileCorrectionResponse(
      restoring ? previous : previewCorrection(previous, {}), updated, restoring,
    )
    if (currentPos >= 0 && (!checkStore.currentCheckId || String(checkStore.currentCheckId) === String(selectedCheckId))) {
      checkStore.updateReference(currentPos, withUndo(currentRefs[currentPos]), { replace: true })
    }
    const historyStore = useHistoryStore.getState()
    const historyRefs = historyStore.selectedCheck?.results || []
    const historyPos = findReferencePosition(historyRefs, ref)
    if (historyPos >= 0 && String(historyStore.selectedCheck?.id) === String(selectedCheckId)) {
      historyStore.updateHistoryReference(selectedCheckId, historyPos, withUndo(historyRefs[historyPos]), { replace: true })
    }
  }

  const setCorrectionError = (k, error) => {
    setCorrectionErrors(prev => ({ ...prev, [k]: error?.response?.data?.detail || error?.message || 'The reference could not be updated. Please try again.' }))
  }

  // When the user accepts a correction we trigger a live re-verify so
  // the badge / status updates without waiting for a full re-run.
  const applyAndReverify = async (ref, i) => {
    const k = keyFor(ref, i)
    if (correctionPending[k]) return
    snapshotIfMissing(k, ref)
    if (!selectedCheckId) {
      setDecision(k, { status: 'applied' })
      return
    }
    setCorrectionPending(prev => ({ ...prev, [k]: true }))
    setCorrectionErrors(prev => ({ ...prev, [k]: null }))
    if (selectedCheckId) {
      const apiRefId = toApiReferenceId(ref, i)
      try {
        const response = await verifyReferenceInCheck(selectedCheckId, apiRefId, {
          apply_correction: true,
          expected_id: ref?.id ?? null,
          expected_index: ref?.index ?? null,
          expected_title: ref?.title ?? null,
        })
        const updated = response?.data?.reference
        if (!updated) throw new Error('The server returned no updated reference. Please try again.')
        commitCorrectionResponse(ref, updated)
        setDecision(k, { status: 'applied' })
      } catch (error) {
        setCorrectionError(k, error)
      } finally {
        setCorrectionPending(prev => ({ ...prev, [k]: false }))
      }
    }
  }

  // Roll an applied fix back to the pre-fix snapshot. Re-runs the
  // verifier against the original cited values so the badge / status
  // returns to what it was before the user accepted the fix. No-op when
  // we don't have a snapshot (e.g. user typed an edit without first
  // accepting, or the snapshot map was cleared on tab unmount).
  const restoreOriginal = async (ref, i) => {
    const k = keyFor(ref, i)
    if (correctionPending[k]) return false
    const snap = originalSnapshots[k] || (ref._pre_correction && snapshotCorrectionFields(
      ref._pre_correction.cited_metadata || ref._pre_correction, true,
    ))
    if (!snap) {
      // No snapshot — best we can do is drop the local decision so the
      // row falls back to its current (post-fix) DB state. The user
      // would need a full re-check to revert.
      setDecision(k, null)
      return true
    }
    if (!selectedCheckId) {
      setDecision(k, null)
      return true
    }
    setCorrectionPending(prev => ({ ...prev, [k]: true }))
    setCorrectionErrors(prev => ({ ...prev, [k]: null }))
    const apiRefId = toApiReferenceId(ref, i)
    try {
      const response = await verifyReferenceInCheck(selectedCheckId, apiRefId, {
        overrides: snap,
        expected_id: ref?.id ?? null,
        expected_index: ref?.index ?? null,
        expected_title: ref?.title ?? null,
      })
      const updated = response?.data?.reference
      if (!updated) throw new Error('The server returned no restored reference. Please try again.')
      commitCorrectionResponse(ref, updated, true)
      setDecision(k, null)
    } catch (error) {
      setCorrectionError(k, error)
      return false
    } finally {
      setCorrectionPending(prev => ({ ...prev, [k]: false }))
    }
    // Drop the snapshot so a subsequent Apply Fix captures a fresh one.
    setOriginalSnapshots(prev => {
      const next = { ...prev }
      delete next[k]
      return next
    })
    return true
  }

  // Restore an accepted correction before recording a rejection.
  const rejectCorrection = async (ref, i, k) => {
    const prevStatus = decisions[k]?.status
    if (prevStatus === 'applied' || prevStatus === 'edited') {
      if (!await restoreOriginal(ref, i)) return
    }
    setDecision(k, { status: 'rejected' })

    const confirmation = (ref.warnings || []).find(w => w.requires_user_confirmation)
    if (confirmation && selectedCheckId) {
      try {
        const response = await decideReferenceWarning(
          selectedCheckId,
          toApiReferenceId(ref, i),
          {
            warning_type: confirmation.error_type || confirmation.warning_type,
            decision: 'dismissed',
            expected_id: ref?.id ?? null,
            expected_index: ref?.index ?? null,
            expected_title: ref?.title ?? null,
          },
        )
        const updated = response?.data?.reference
        if (updated) {
          const currentRefs = useCheckStore.getState().references || []
          const currentPos = findReferencePosition(currentRefs, ref)
          if (currentPos >= 0) useCheckStore.getState().updateReference(currentPos, updated)

          const historyRefs = useHistoryStore.getState().selectedCheck?.results || []
          const historyPos = findReferencePosition(historyRefs, ref)
          if (historyPos >= 0) {
            useHistoryStore.getState().updateHistoryReference(selectedCheckId, historyPos, updated)
          }
        }
      } catch {
        // Keep the local decision visible; the user can retry after reopening.
      }
    }
  }

  const applyAllVisible = async () => {
    // Capture the current target set and preserve user-edited rows.
    const targets = []
    filtered.forEach(({ ref, position: i }) => {
      const k = keyFor(ref, i)
      if (decisions[k]?.status === 'edited') return
      // A possible alternative may be a completely different paper. Require
      // an explicit per-row decision; never accept it via the bulk action.
      if ((ref.warnings || []).some(w => w.requires_user_confirmation)) return
      targets.push({ ref, i, k })
    })
    if (targets.length) {
      // Re-verify the applied refs in parallel (cap 4) so the badge updates.
      const queue = targets.slice()
      const worker = async () => {
        while (queue.length) {
          const { ref, i } = queue.shift()
          await applyAndReverify(ref, i)
        }
      }
      await Promise.all([worker(), worker(), worker(), worker()])
    }
  }
  const resetDecisions = async () => {
    const restored = []
    for (const { ref, position } of categorized) {
      const k = keyFor(ref, position)
      if (decisions[k]?.status === 'applied' || decisions[k]?.status === 'edited') {
        if (await restoreOriginal(ref, position)) restored.push(k)
      } else restored.push(k)
    }
    setDecisions(prev => Object.fromEntries(Object.entries(prev).filter(([key]) => !restored.includes(key))))
  }

  const startEditing = (k, currentText) => {
    setEditingKey(k); setEditBuffer(currentText)
  }
  const saveEdit = (k) => {
    setDecision(k, { status: 'edited', text: editBuffer })
    setEditingKey(null); setEditBuffer('')
  }
  const cancelEdit = () => { setEditingKey(null); setEditBuffer('') }

  // Font matched to the citation style (serif for narrative styles,
  // monospace for BibTeX/\bibitem). Applied to both diff sides + the
  // edit textarea so the preview matches what'll land in the document.
  const styleFont = STYLE_FONT[format] || 'inherit'
  const isMonoStyle = format === 'bibtex' || format === 'bibitem'

  const acceptedRefs = useMemo(() => {
    // Order respects the displayed (filtered + sorted) order so the
    // exported list matches what the user sees.
    return filtered
      .map(({ ref, position: i }) => ({ ref, i, key: keyFor(ref, i) }))
      .filter(({ key }) => decisions[key]?.status === 'applied' || decisions[key]?.status === 'edited')
  }, [filtered, decisions])

  const acceptedText = useMemo(() => {
    return acceptedRefs
      .map(({ ref, i, key }) => decisions[key]?.text || exportReferenceAsStyle(ref, format, i))
      .join('\n\n')
  }, [acceptedRefs, decisions, format])

  const copy = async (key, text) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedKey(key)
      setTimeout(() => setCopiedKey((k) => (k === key ? null : k)), 1500)
    } catch { /* clipboard may be unavailable in some WebView contexts */ }
  }

  const exportChangedList = () => {
    if (acceptedRefs.length === 0) return
    const { ext, mime } = STYLE_EXT[format] || STYLE_EXT.plaintext
    const filename = `sourceverifier-corrections-applied-${new Date().toISOString().slice(0,10)}.${ext}`
    downloadAsFile(acceptedText, filename, mime)
  }

  if (focused && filtered.length === 0) {
    const position = references.findIndex((ref, i) => referenceRowIdentity(ref, i) === focusReferenceKey)
    const ref = references[position]
    return ref ? (
      <div className="space-y-2 text-sm">
        <p><strong>Cited:</strong> {renderCited(ref, position) || ref.title || "No citation text available."}</p>
        <p>No actionable correction for this reference.</p>
      </div>
    ) : null
  }

  if (categorized.length === 0) {
    return (
      <div className="rounded-lg border p-6 text-center text-sm" style={{
        borderColor: 'var(--color-border)',
        backgroundColor: 'var(--color-bg-secondary)',
        color: 'var(--color-text-secondary)',
      }}>
        No actionable corrections.
      </div>
    )
  }

  const appliedCount = Object.values(decisions).filter(d => d.status === 'applied' || d.status === 'edited').length
  const rejectedCount = Object.values(decisions).filter(d => d.status === 'rejected').length

  return (
    <div className="space-y-3">
      {!focused && <>
      {/* Toolbar */}
      <div className="p-3 rounded-lg border space-y-2"
        style={{ borderColor: 'var(--color-border)', backgroundColor: 'var(--color-bg-secondary)' }}>
        <div className="flex items-center justify-between flex-wrap gap-2">
          <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            <strong style={{ color: 'var(--color-text-primary)' }}>{filtered.length}</strong>{' '}
            of {categorized.length} flagged shown
            {' · '}
            <span style={{ color: 'var(--color-success, #22c55e)' }}>{appliedCount} applied</span>
            {' · '}
            <span style={{ color: 'var(--color-text-muted)' }}>{rejectedCount} rejected</span>
            {summaryActive && (
              <span className="ml-1">— filtered by {statusFilter.join(', ')} (Summary chips)</span>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <label className="text-xs flex items-center gap-1" style={{ color: 'var(--color-text-secondary)' }}>
              <input type="checkbox" checked={showDiff} onChange={(e) => setShowDiff(e.target.checked)} />
              Highlight diff
            </label>
            <select
              value={format}
              onChange={(e) => setFormat(e.target.value, { userSelected: true })}
              className="px-2 py-1 rounded border text-xs"
              style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
              title="Citation style"
            >
              {CITATION_STYLES.map(s => <option key={s.id} value={s.id}>{s.label}</option>)}
              {customStyles.length > 0 && <optgroup label="Custom">
                {customStyles.map(s => <option key={s.id} value={`custom:${s.id}`}>{s.label || s.id}</option>)}
              </optgroup>}
            </select>
            <button
              onClick={() => setShowStyleCustomize(v => !v)}
              className="px-2 py-1 rounded-md text-xs font-medium"
              style={{
                border: '1px solid var(--color-border)',
                background: showStyleCustomize ? 'var(--color-bg-tertiary)' : 'var(--color-bg-primary)',
                color: 'var(--color-text-secondary)',
              }}
              title="Tune authors / URL / build a custom style"
            >
              {showStyleCustomize ? 'Hide style options' : 'Customize style'}
            </button>
          </div>
        </div>

        {showStyleCustomize && (
          <div
            className="rounded-md border p-3 mt-2 text-xs space-y-2"
            style={{ borderColor: 'var(--color-border)', background: 'var(--color-bg-tertiary)' }}
          >
            {!format.startsWith('custom:') && (
              <div className="flex flex-wrap items-center gap-3">
                <label className="flex items-center gap-1">
                  Max authors:
                  <input
                    type="number" min="1" max="50"
                    value={effectiveOptions.max_authors ?? ''}
                    placeholder={String(styleDefaults.max_authors ?? '')}
                    onChange={(e) => setStyleOptions({ ...styleOptions, max_authors: e.target.value ? parseInt(e.target.value, 10) : null }, { userSelected: true })}
                    className="px-1.5 py-0.5 rounded border w-16"
                    style={{ background: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
                  />
                </label>
                <label className="flex items-center gap-1">
                  Use et al. when ≥
                  <input
                    type="number" min="2" max="50"
                    value={effectiveOptions.et_al_threshold ?? ''}
                    placeholder={String(styleDefaults.et_al_threshold ?? '')}
                    onChange={(e) => setStyleOptions({ ...styleOptions, et_al_threshold: e.target.value ? parseInt(e.target.value, 10) : null }, { userSelected: true })}
                    className="px-1.5 py-0.5 rounded border w-16"
                    style={{ background: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
                  />
                  authors
                </label>
                <label className="flex items-center gap-1">
                  <input
                    type="checkbox"
                    checked={effectiveOptions.include_url !== false}
                    onChange={(e) => setStyleOptions({ ...styleOptions, include_url: e.target.checked }, { userSelected: true })}
                  />
                  Include URL
                </label>
                <button
                  onClick={() => setStyleOptions({}, { userSelected: true })}
                  className="ml-auto underline"
                  style={{ color: 'var(--color-text-muted)' }}
                >Reset to style defaults</button>
              </div>
            )}

            <details className="mt-1">
              <summary className="cursor-pointer" style={{ color: 'var(--color-text-secondary)' }}>
                + New custom style (template)
              </summary>
              <div className="mt-2 space-y-2">
                <div className="flex gap-2 flex-wrap">
                  <input
                    placeholder="Name (e.g. 'Lancet')"
                    value={newCustomStyle.label}
                    onChange={(e) => setNewCustomStyle({ ...newCustomStyle, label: e.target.value })}
                    className="px-2 py-1 rounded border flex-1 min-w-[160px]"
                    style={{ background: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
                  />
                  <button
                    onClick={handleSaveCustomStyle}
                    className="px-3 py-1 rounded-md text-xs font-medium"
                    style={{ background: 'var(--color-accent, #3b82f6)', color: 'white' }}
                  >Save style</button>
                </div>
                <textarea
                  rows={2}
                  value={newCustomStyle.template}
                  onChange={(e) => setNewCustomStyle({ ...newCustomStyle, template: e.target.value })}
                  className="w-full px-2 py-1 rounded border font-mono"
                  style={{ background: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)', fontSize: '0.75rem' }}
                />
                <div style={{ color: 'var(--color-text-muted)' }}>
                  Placeholders: <code>{'{authors}'}</code> <code>{'{title}'}</code> <code>{'{year}'}</code> <code>{'{venue}'}</code> <code>{'{doi}'}</code> <code>{'{arxiv_id}'}</code> <code>{'{url}'}</code> <code>{'{index}'}</code>
                </div>
              </div>
            </details>

            {customStyles.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mt-1">
                {customStyles.map(s => (
                  <span
                    key={s.id}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full"
                    style={{ background: 'var(--color-bg-primary)', border: '1px solid var(--color-border)', color: 'var(--color-text-secondary)' }}
                  >
                    {s.label || s.id}
                    <button
                      onClick={() => handleDeleteCustomStyle(s.id)}
                      style={{ color: 'var(--color-error, #ef4444)' }}
                      title="Delete this custom style"
                    >×</button>
                  </span>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="flex items-center gap-2 flex-wrap">
          <button onClick={applyAllVisible} disabled={filtered.length === 0 || Object.values(correctionPending).some(Boolean)}
            className="px-3 py-1 rounded text-xs font-medium"
            style={{ backgroundColor: 'var(--color-success, #22c55e)', color: 'white', opacity: filtered.length === 0 ? 0.5 : 1 }}
            type="button"
          >Apply all visible</button>
          <button onClick={resetDecisions} disabled={appliedCount + rejectedCount === 0 || Object.values(correctionPending).some(Boolean)}
            className="px-3 py-1 rounded text-xs font-medium border"
            style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)', opacity: (appliedCount + rejectedCount) === 0 ? 0.5 : 1 }}
            type="button"
          >Reset decisions</button>
          <button onClick={() => copy('__applied__', acceptedText)} disabled={appliedCount === 0}
            className="px-3 py-1 rounded text-xs font-medium border"
            style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)', opacity: appliedCount === 0 ? 0.5 : 1 }}
            type="button"
          >{copiedKey === '__applied__' ? '✓ Copied' : 'Copy applied'}</button>
          <button onClick={exportChangedList} disabled={appliedCount === 0}
            className="px-3 py-1 rounded text-xs font-medium"
            style={{ backgroundColor: 'var(--color-accent, #3b82f6)', color: 'white', opacity: appliedCount === 0 ? 0.5 : 1 }}
            type="button"
            title="Download just the corrections you applied, in the selected style"
          >Export changed list ({appliedCount})</button>
          <button onClick={() => setShowAdd(v => !v)} disabled={!selectedCheckId}
            className="px-3 py-1 rounded text-xs font-medium border"
            style={{
              backgroundColor: 'var(--color-bg-primary)',
              borderColor: 'var(--color-border)',
              color: 'var(--color-text-primary)',
              opacity: selectedCheckId ? 1 : 0.5,
            }}
            type="button"
            title="Add a new reference to this check"
          >+ Add reference</button>
        </div>
      </div>


      {showAdd && (
        <div className="p-3 rounded-lg border space-y-2"
          style={{ borderColor: 'var(--color-border)', backgroundColor: 'var(--color-bg-secondary)' }}>
          <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
            Adds a new reference to this check with status <code>pending</code>. Re-run the check to fully verify it.
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
            <input type="text" placeholder="Title" value={newRef.title} onChange={(e) => setNewRef({ ...newRef, title: e.target.value })} className="px-2 py-1 rounded border text-xs" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <input type="text" placeholder="Authors (comma-separated)" value={newRef.authors} onChange={(e) => setNewRef({ ...newRef, authors: e.target.value })} className="px-2 py-1 rounded border text-xs" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <input type="number" placeholder="Year" value={newRef.year} onChange={(e) => setNewRef({ ...newRef, year: e.target.value })} className="px-2 py-1 rounded border text-xs" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <input type="text" placeholder="DOI (10.xxxx/xxxx)" value={newRef.doi} onChange={(e) => setNewRef({ ...newRef, doi: e.target.value })} className="px-2 py-1 rounded border text-xs" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
            <input type="text" placeholder="arXiv ID" value={newRef.arxiv_id} onChange={(e) => setNewRef({ ...newRef, arxiv_id: e.target.value })} className="px-2 py-1 rounded border text-xs" style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }} />
          </div>
          <div className="flex gap-2">
            <button onClick={handleAddRef} disabled={busyKey === '__add__'}
              className="px-3 py-1 rounded text-xs font-medium"
              style={{ backgroundColor: 'var(--color-success, #22c55e)', color: 'white', opacity: busyKey === '__add__' ? 0.5 : 1 }}
              type="button"
            >{busyKey === '__add__' ? 'Adding…' : 'Save reference'}</button>
            <button onClick={() => setShowAdd(false)} className="px-3 py-1 rounded text-xs font-medium border" type="button"
              style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
            >Cancel</button>
          </div>
        </div>
      )}

      {/* Undo strip — appears after the user removes a ref from this
          tab. Mirrors the strip in the References tab so the same
          stash is visible regardless of which view did the remove. */}
      {removedRefs && removedRefs.length > 0 && (
        <div
          className="px-3 py-2 rounded-lg border text-xs flex items-center gap-2 flex-wrap"
          style={{
            borderColor: 'var(--color-border)',
            background: 'var(--color-bg-tertiary)',
            color: 'var(--color-text-secondary)',
          }}
        >
          <span style={{ fontWeight: 600 }}>
            Removed ({removedRefs.length})
          </span>
          <span style={{ color: 'var(--color-text-muted)' }}>
            — click Undo to put a reference back and re-verify.
          </span>
          <div className="flex flex-wrap gap-1.5 ml-auto">
            {removedRefs.slice(0, 6).map(snap => {
              const label = (snap.title || snap.doi || snap.arxiv_id || '(untitled)').toString()
              const short = label.length > 48 ? `${label.slice(0, 48)}…` : label
              return (
                <button
                  key={snap._stashKey}
                  onClick={() => handleRestoreRef(snap)}
                  disabled={!!globalBusy}
                  className="px-2 py-0.5 rounded-md"
                  style={{
                    border: '1px solid var(--color-border)',
                    background: 'var(--color-bg-primary)',
                    color: 'var(--color-text-secondary)',
                    opacity: globalBusy ? 0.6 : 1,
                  }}
                  title={`Undo remove: ${label}`}
                >
                  ↺ {short}
                </button>
              )
            })}
            {removedRefs.length > 6 && (
              <span style={{ color: 'var(--color-text-muted)' }}>
                +{removedRefs.length - 6} more
              </span>
            )}
            <button
              onClick={clearRemovedRefs}
              className="px-2 py-0.5 rounded-md"
              style={{
                border: '1px solid transparent',
                background: 'transparent',
                color: 'var(--color-text-muted)',
              }}
              title="Discard the undo list"
            >
              Clear
            </button>
          </div>
        </div>
      )}

      </>}
      {/* Rows */}
      <div className="space-y-2">
        {filtered.map(({ ref, tags, position }) => {
          const i = position
          const key = keyFor(ref, i)
          const decision = decisions[key] || (focused && ref._pre_correction ? { status: 'applied' } : null)
          const isConfirmation = (ref.warnings || []).some(w => w.requires_user_confirmation)
          const keptCited = ref.match_decision === 'kept_cited'
            || (decision?.status === 'rejected' && isConfirmation)
          const correctedStr = renderCorrected(ref, i)
          const citedStr = renderCited(ref, i)
          const ops = showDiff && decision?.status !== 'edited' ? wordDiff(citedStr, correctedStr) : null
          const tagBadges = Object.entries(CATEGORY_META).filter(([id]) => tags.has(id)).map(([id, m]) => ({ id, ...m }))

          const decisionTint =
            decision?.status === 'applied' ? 'rgba(34,197,94,0.07)' :
            decision?.status === 'rejected' ? 'rgba(148,163,184,0.07)' :
            decision?.status === 'edited' ? 'rgba(59,130,246,0.07)' :
            'transparent'

          return (
            <div key={key}
              className="rounded-lg border overflow-hidden transition-colors"
              style={{ borderColor: 'var(--color-border)', backgroundColor: 'var(--color-bg-secondary)' }}
            >
              <div className="px-3 py-1.5 text-xs flex items-center justify-between gap-2 flex-wrap"
                style={{
                  backgroundColor: 'var(--color-bg-tertiary)',
                  color: 'var(--color-text-secondary)',
                  borderBottom: '1px solid var(--color-border)',
                }}>
                <div className="flex items-center gap-2 min-w-0">
                  <strong style={{ color: 'var(--color-text-primary)' }} className="truncate">
                    [{correctionDisplayNumber(ref)}] {ref.title || '(no title)'}
                  </strong>
                  <div className="flex gap-1 flex-shrink-0">
                    {tagBadges.map(t => (
                      <span key={t.id} className="text-[10px] px-1.5 py-0.5 rounded-full"
                        style={{ backgroundColor: t.color, color: 'white' }}>
                        {t.label.replace(/s$/, '')}
                      </span>
                    ))}
                    {decision && (
                      <span className="text-[10px] px-1.5 py-0.5 rounded-full" style={{
                        backgroundColor:
                          decision.status === 'applied' ? 'var(--color-success, #22c55e)' :
                          decision.status === 'rejected' ? 'var(--color-text-muted, #94a3b8)' :
                          'var(--color-accent, #3b82f6)',
                        color: 'white',
                      }}>
                        {decision.status}
                      </span>
                    )}
                  </div>
                </div>
                <div className="flex items-center gap-1 flex-wrap">
                  {keptCited ? (
                    <span className="px-2 py-0.5 rounded text-xs" style={{
                      backgroundColor: 'var(--color-text-muted, #94a3b8)',
                      color: 'white',
                    }}>Kept as cited</span>
                  ) : (<>
                  <button onClick={() => applyAndReverify(ref, i)}
                    disabled={!!correctionPending[key]}
                    className="px-2 py-0.5 rounded text-xs"
                    style={{ backgroundColor: decision?.status === 'applied' ? 'var(--color-success, #22c55e)' : 'var(--color-bg-primary)',
                             color: decision?.status === 'applied' ? 'white' : 'var(--color-text-primary)',
                             border: '1px solid var(--color-border)' }}
                    type="button"
                    title={isConfirmation
                      ? 'Replace the cited metadata with the matched paper shown under Suggested correction.'
                      : 'Apply the metadata shown under Suggested correction.'}
                  >{correctionPending[key] ? 'Checking…' : isConfirmation ? 'Use matched paper' : 'Apply fix'}</button>
                  <button onClick={() => rejectCorrection(ref, i, key)}
                    disabled={!!correctionPending[key]}
                    className="px-2 py-0.5 rounded text-xs"
                    style={{ backgroundColor: decision?.status === 'rejected' ? 'var(--color-text-muted, #94a3b8)' : 'var(--color-bg-primary)',
                             color: decision?.status === 'rejected' ? 'white' : 'var(--color-text-primary)',
                             border: '1px solid var(--color-border)' }}
                    type="button"
                    title={isConfirmation
                      ? 'Keep the reference exactly as cited and reject this possible match.'
                      : 'Keep the reference as cited and do not apply this correction.'}
                  >{isConfirmation ? 'Keep cited reference' : "Don't apply"}</button>
                  </>)}
                  <button onClick={() => startEditing(key, correctedStr)}
                    className="px-2 py-0.5 rounded text-xs"
                    style={{ backgroundColor: editingKey === key ? 'var(--color-accent, #3b82f6)' : 'var(--color-bg-primary)',
                             color: editingKey === key ? 'white' : 'var(--color-text-primary)',
                             border: '1px solid var(--color-border)' }}
                    type="button"
                  >Edit</button>
                  <button onClick={() => copy(key, correctedStr)}
                    className="px-2 py-0.5 rounded text-xs"
                    style={{ backgroundColor: 'var(--color-bg-primary)', color: 'var(--color-text-primary)', border: '1px solid var(--color-border)' }}
                    type="button"
                  >{copiedKey === key ? '✓' : 'Copy'}</button>
                  {(decision?.status === 'applied' || decision?.status === 'edited') && (
                    <button onClick={() => restoreOriginal(ref, i)}
                      disabled={!!correctionPending[key]}
                      className="px-2 py-0.5 rounded text-xs"
                      style={{
                        backgroundColor: 'var(--color-bg-primary)',
                        color: 'var(--color-accent, #3b82f6)',
                        border: '1px solid var(--color-border)',
                      }}
                      type="button"
                      title={originalSnapshots[key] || ref._pre_correction
                        ? 'Roll this fix back to the original cited values and re-verify.'
                        : 'Clear this local decision.'}
                    >↺ Restore</button>
                  )}
                  {correctionErrors[key] && <p role="alert" className="w-full text-xs" style={{ color: 'var(--color-error, #ef4444)' }}>{correctionErrors[key]}</p>}
                  {/* Remove/Suggest need the undo bar and suggestion panel, which only the Corrections tab shows. */}
                  {!focused && (() => {
                    const ident = referenceRowIdentity(ref, i)
                    const removing = isRemoving(ident)
                    const suggesting = isSuggesting(ident)
                    const disabled = removing || suggesting || !!globalBusy || !!correctionPending[key] || !selectedCheckId
                    return (
                      <>
                        <button onClick={() => handleSuggestAlt(ref, i)} disabled={disabled}
                          className="px-2 py-0.5 rounded text-xs"
                          style={{
                            backgroundColor: 'var(--color-bg-primary)',
                            color: 'var(--color-accent, #3b82f6)',
                            border: '1px solid var(--color-border)',
                            opacity: disabled ? 0.5 : 1,
                          }}
                          type="button"
                          title="Search for real papers that may match this citation"
                        >{suggesting ? '…' : 'Suggest alternative'}</button>
                        <button onClick={() => handleRemoveRef(ref, i)} disabled={disabled}
                          className="px-2 py-0.5 rounded text-xs"
                          style={{
                            backgroundColor: 'var(--color-bg-primary)',
                            color: 'var(--color-error, #ef4444)',
                            border: '1px solid var(--color-border)',
                            opacity: disabled ? 0.5 : 1,
                          }}
                          type="button"
                          title="Drop this reference from the check (counters update live)"
                        >{removing ? '…' : 'Remove'}</button>
                      </>
                    )
                  })()}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2" style={{ backgroundColor: decisionTint }}>
                <div className="p-3" style={{ minWidth: 0 }}>
                  <div className="text-[10px] uppercase tracking-wider mb-1" style={{ color: 'var(--color-text-secondary)' }}>
                    As cited
                  </div>
                  <div style={{ color: 'var(--color-text-primary)' }}>
                    {ops ? <DiffSide ops={ops} side="cited" fontFamily={styleFont} /> : (
                      <pre className="text-xs whitespace-pre-wrap break-words m-0" style={{ fontFamily: styleFont }}>{citedStr}</pre>
                    )}
                  </div>
                  {(ref.errors || []).length > 0 && (
                    <ul className="mt-2 text-[11px] list-disc list-inside" style={{ color: 'var(--color-error, #ef4444)' }}>
                      {(ref.errors || []).slice(0, 4).map((e, j) => (
                        <li key={j}>{formatIssueLine(e)}</li>
                      ))}
                    </ul>
                  )}
                  <ReferenceSourceDetails reference={ref} checkId={selectedCheckId} />
                </div>
                <div className="p-3" style={{ borderLeft: '1px solid var(--color-border)', minWidth: 0 }}>
                  <div className="text-[10px] uppercase tracking-wider mb-1 flex items-center gap-1" style={{ color: 'var(--color-text-secondary)' }}>
                    {keptCited ? 'Outcome' : 'Suggested correction'}
                    {decision?.status === 'edited' && <span style={{ color: 'var(--color-accent, #3b82f6)' }}>(edited)</span>}
                  </div>
                    {keptCited ? (
                      <div className="text-xs" style={{ color: 'var(--color-text-secondary)' }}>
                        Kept exactly as cited. The possible database match was rejected.
                      </div>
                    ) : editingKey === key ? (
                    <div className="space-y-2">
                      <textarea
                        value={editBuffer}
                        onChange={(e) => setEditBuffer(e.target.value)}
                        rows={Math.min(12, Math.max(4, editBuffer.split('\n').length + 1))}
                        className={`w-full p-2 rounded text-xs ${isMonoStyle ? 'font-mono' : ''}`}
                        style={{
                          backgroundColor: 'var(--color-bg-primary)',
                          color: 'var(--color-text-primary)',
                          border: '1px solid var(--color-border)',
                          fontFamily: styleFont,
                        }}
                      />
                      <div className="flex gap-2">
                        <button onClick={() => saveEdit(key)}
                          className="px-3 py-1 rounded text-xs font-medium"
                          style={{ backgroundColor: 'var(--color-accent, #3b82f6)', color: 'white' }}
                          type="button"
                        >Save edit</button>
                        <button onClick={cancelEdit}
                          className="px-3 py-1 rounded text-xs font-medium border"
                          style={{ backgroundColor: 'var(--color-bg-primary)', borderColor: 'var(--color-border)', color: 'var(--color-text-primary)' }}
                          type="button"
                        >Cancel</button>
                      </div>
                    </div>
                  ) : (
                    <div className="p-2 rounded" style={{
                      backgroundColor: 'var(--color-bg-primary)',
                      color: 'var(--color-text-primary)',
                    }}>
                      {ops ? <DiffSide ops={ops} side="corrected" fontFamily={styleFont} /> : (
                        <pre className="text-xs whitespace-pre-wrap break-words m-0" style={{ fontFamily: styleFont }}>{correctedStr}</pre>
                      )}
                    </div>
                  )}
                  {/* "Source:" link removed in v0.7.25 — it surfaces the
                      verifier database URL which isn't a correction in
                      its own right. Users found it redundant noise on
                      the corrections card. The same URL still appears
                      in the References tab's Verification block where
                      it belongs as provenance, not as a fix to apply. */}
                </div>
              </div>
              {suggestFor?.ref_id === referenceRowIdentity(ref, i) && (
                <SuggestAltPanel
                  suggestFor={suggestFor}
                  onClose={() => setSuggestFor(null)}
                />
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}


