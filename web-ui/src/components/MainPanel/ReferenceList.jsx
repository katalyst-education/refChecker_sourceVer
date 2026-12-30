import { useMemo } from 'react'
import ReferenceCard from '../ReferenceCard/ReferenceCard'
import { useCheckStore } from '../../stores/useCheckStore'
import { applyStatusFilter, getEffectiveReferenceStatus, getReviewList } from '../../utils/referenceStatus'
import useReferenceActions from '../../hooks/useReferenceActions'
import { useStyleStore } from '../../stores/useStyleStore'
import {
  CITATION_STYLES,
  filterIssuesForStyle,
  listCustomCitationStyles,
} from '../../utils/formatters'
import { referenceRowIdentity } from '../../utils/referenceIdentity'
import {
  AddReferencePanel,
  SuggestAltPanel,
  ReferenceRowActions,
} from './ReferenceActionsBar'

const UNSTORED_STATUSES = new Set(['pending', 'checking', 'unchecked'])

/**
 * Derive status from reference data, trusting backend final statuses
 * @param {Object} ref - Reference object
 * @param {boolean} isCheckComplete - Whether the overall check has completed/cancelled
 */
const computeDerivedStatus = (ref, isCheckComplete = false) => {
  return getEffectiveReferenceStatus(ref, isCheckComplete)
}

/**
 * List of references being checked
 */
export default function ReferenceList({
  references, isLoading, isCheckComplete = false, referenceLists = [], activeList = null,
}) {
  const statusFilter = useCheckStore(s => s.statusFilter)
  const {
    selectedCheckId,
    canRemoveOrRestore,
    busyKey,
    globalBusy,
    showAdd,
    setShowAdd,
    newRef,
    setNewRef,
    suggestFor,
    setSuggestFor,
    handleAddRef,
    handleRemoveRef,
    handleSuggestAlt,
    handleReverify,
    handleReverifyAllDatabases,
    handleMoveReviewList,
    getReferenceSearchOperation,
    handleCancelReferenceSearch,
    handleEditMetadata,
    handleRestoreExtractedMetadata,
    removedRefs,
    handleRestoreRef,
    clearRemovedRefs,
    getReverifyAction,
    isReverifying,
    isSuggesting,
    isRemoving,
    isMoving,
  } = useReferenceActions()

  const activeStyle = useStyleStore(s => s.format)
  const listId = activeList?.id || 'automated'
  const canMoveReference = selectedCheckId > 0 && isCheckComplete && referenceLists.length > 0

  // Memoize all derived data to ensure consistency within a render
  const { sortedReferences, filteredReferences, positions } = useMemo(() => {
    const originalPositions = new Map((references || []).map((ref, position) => [ref, position]))
    const sorted = (references || []).filter(ref => getReviewList(ref) === listId).sort((a, b) => {
      const aIndex = typeof a?.index === 'number' ? a.index : Number.MAX_SAFE_INTEGER
      const bIndex = typeof b?.index === 'number' ? b.index : Number.MAX_SAFE_INTEGER
      return aIndex - bIndex
    })

    // Apply style-aware issue filtering BEFORE deriving status. Without
    // this, a ref whose only issue is a style-suppressed venue mismatch
    // (e.g. "AJNR Am J Neuroradiol" under Vancouver) renders with a red
    // error indicator on the row even though the Summary chips, health
    // badge, and Corrections tab — all of which DO style-filter —
    // report 0 errors / 0 corrections / 100% health. Aligning the row's
    // status with the rest of the UI removes that contradiction.
    const styleFiltered = sorted.map(ref => {
      const filteredErrors = filterIssuesForStyle(ref.errors, ref, activeStyle)
      const filteredWarnings = filterIssuesForStyle(ref.warnings, ref, activeStyle)
      if (filteredErrors === ref.errors && filteredWarnings === ref.warnings) {
        return ref
      }
      return { ...ref, errors: filteredErrors, warnings: filteredWarnings }
    })

    const normalized = styleFiltered.map(ref => ({
      ...ref,
      status: computeDerivedStatus(ref, isCheckComplete),
      errors: Array.isArray(ref.errors) ? ref.errors : [],
      warnings: Array.isArray(ref.warnings) ? ref.warnings : [],
    }))

    // Keep the list filter and the Summary chips on the same shared status
    // contract. In particular, a reference verified from a website is part of
    // the verified bucket even though it has a distinct display icon.
    const filtered = listId === 'automated'
      ? applyStatusFilter(normalized, statusFilter, isCheckComplete) : normalized

    return { sortedReferences: sorted, filteredReferences: filtered,
      positions: new Map(normalized.map((ref, i) => [ref, originalPositions.get(sorted[i])])) }
  }, [references, statusFilter, isCheckComplete, activeStyle, listId])

  if (isLoading) {
    return (
        <div
            className="rounded-lg border p-8 text-center"
            style={{
              backgroundColor: 'var(--color-bg-secondary)',
              borderColor: 'var(--color-border)',
            }}
        >
          <svg
              className="animate-spin h-8 w-8 mx-auto mb-3"
              fill="none"
              viewBox="0 0 24 24"
              style={{ color: 'var(--color-accent)' }}
          >
            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
          </svg>
          <p style={{ color: 'var(--color-text-muted)' }}>
            Loading references...
          </p>
        </div>
    )
  }

  if (!activeList && !references?.length) {
    // Differentiate "still extracting" from "extractor finished and found
    // nothing" — the latter case used to look identical to a working check
    // mid-extraction, which confused users into thinking the tool had hung.
    const finished = !!isCheckComplete
    return (
        <div
            className="rounded-lg border p-8 text-center"
            style={{
              backgroundColor: 'var(--color-bg-secondary)',
              borderColor: finished ? 'var(--color-warning, #f59e0b)' : 'var(--color-border)',
            }}
        >
          <svg
              className="w-12 h-12 mx-auto mb-3 opacity-60"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
              style={{ color: finished ? 'var(--color-warning, #f59e0b)' : 'var(--color-text-muted)' }}
          >
            {finished ? (
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 9v3.75m-9.303 3.376c-.866 1.5.217 3.374 1.948 3.374h14.71c1.73 0 2.813-1.874 1.948-3.374L13.949 3.378c-.866-1.5-3.032-1.5-3.898 0L2.697 16.126zM12 15.75h.007v.008H12v-.008z" />
            ) : (
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
            )}
          </svg>
          <p style={{ color: 'var(--color-text-primary)', fontWeight: 600 }}>
            {finished ? 'No references found in this document' : 'No references extracted yet'}
          </p>
          <p
              className="text-sm mt-1"
              style={{ color: 'var(--color-text-muted)' }}
          >
            {finished
                ? 'The extractor finished but produced zero references. The file may have no bibliography, the wrong format, or the extraction mode may need to be changed (Settings → Reference Extraction).'
                : 'References will appear here as they are found.'}
          </p>
        </div>
    )
  }

  return (
      <div
          className="rounded-lg border overflow-hidden relative"
          style={{
            backgroundColor: 'var(--color-bg-secondary)',
            borderColor: 'var(--color-border)',
          }}
      >
        <div
            className="px-4 py-3 border-b flex flex-wrap items-center justify-between gap-2"
            style={{ borderColor: 'var(--color-border)', minHeight: '48px' }}
        >
          <h3
              className="min-w-0 break-words font-semibold"
              style={{ color: 'var(--color-text-primary)' }}
          >
            {activeList?.name || 'References'} ({sortedReferences.length})
          </h3>
          <div className="flex flex-wrap items-center gap-3">
            {!activeList && statusFilter.length > 0 && (
                <span
                    className="text-sm px-2 py-1 rounded"
                    style={{
                      backgroundColor: 'var(--color-bg-tertiary)',
                      color: 'var(--color-text-secondary)'
                    }}
                >
              Showing {filteredReferences.length} ({statusFilter.join(', ')})
            </span>
            )}
            {selectedCheckId && <SuggestionStylePicker />}
            {selectedCheckId && !activeList && (
                <button
                    onClick={() => setShowAdd(v => !v)}
                    className="text-xs px-2 py-1 rounded"
                    style={{
                      border: '1px solid var(--color-border)',
                      background: 'var(--color-bg-tertiary)',
                      color: 'var(--color-text-secondary)',
                    }}
                    title="Add a missing reference and verify it"
                >
                  {showAdd ? 'Cancel' : '+ Add reference'}
                </button>
            )}
          </div>
        </div>

        {showAdd && !activeList && (
            <AddReferencePanel
                newRef={newRef}
                setNewRef={setNewRef}
                busyKey={busyKey}
                onSave={handleAddRef}
                onCancel={() => setShowAdd(false)}
            />
        )}

        <RemovedRefsStrip
            removedRefs={removedRefs}
            busyKey={busyKey}
            onRestore={canRemoveOrRestore ? handleRestoreRef : undefined}
            onClear={clearRemovedRefs}
        />

        <div
            className="divide-y"
            style={{ borderColor: 'var(--color-border)' }}
        >
          {!filteredReferences.length && (
            <p className="p-4 text-sm" style={{ color: 'var(--color-text-muted)' }}>
              {activeList ? 'No references in this list.'
                : statusFilter.length ? 'No references match the selected filters.' : 'No references in this view.'}
            </p>
          )}
          {filteredReferences.map((ref, displayIndex) => (
              <div key={referenceRowIdentity(ref, displayIndex)}>
                <ReferenceCard
                    reference={ref}
                    index={ref.index ?? displayIndex}
                    displayIndex={displayIndex}
                    labelPosition={positions.get(ref)}
                    totalRefs={references?.length || 0}
                    isCheckComplete={isCheckComplete}
                />
                {selectedCheckId && (() => {
                  const ident = referenceRowIdentity(ref, displayIndex)
                  // A terminal check stores no result for its unchecked rows:
                  // editing or removing them could only end in 404.
                  const stored = !(isCheckComplete && UNSTORED_STATUSES.has(String(ref.status || '').toLowerCase()))
                  return (
                      <ReferenceRowActions
                          reference={ref}
                          displayIndex={displayIndex}
                          selectedCheckId={selectedCheckId}
                          onSuggest={handleSuggestAlt}
                          onRemove={stored && canRemoveOrRestore ? handleRemoveRef : undefined}
                          onReverify={handleReverify}
                          onReverifyAllDatabases={handleReverifyAllDatabases}
                          onMoveReviewList={canMoveReference ? handleMoveReviewList : undefined}
                          referenceLists={referenceLists}
                          searchOperation={getReferenceSearchOperation(ref, displayIndex)}
                          onCancelReferenceSearch={handleCancelReferenceSearch}
                          onEditMetadata={stored ? handleEditMetadata : undefined}
                          onRestoreExtractedMetadata={handleRestoreExtractedMetadata}
                          reverifyBusy={isReverifying(ident)}
                          reverifyAction={getReverifyAction(ident)}
                          suggestBusy={isSuggesting(ident)}
                          removeBusy={isRemoving(ident)}
                          moveBusy={isMoving(ident)}
                          globalBusy={!!globalBusy}
                      />
                  )
                })()}
                {suggestFor?.ref_id === referenceRowIdentity(ref, displayIndex) && (
                    <SuggestAltPanel
                        suggestFor={suggestFor}
                        onClose={() => setSuggestFor(null)}
                    />
                )}
              </div>
          ))}
        </div>
      </div>
  )
}

function SuggestionStylePicker() {
  const format = useStyleStore(s => s.format)
  const setFormat = useStyleStore(s => s.setFormat)
  const customs = listCustomCitationStyles()

  return (
    <label className="text-xs flex items-center gap-1" style={{ color: 'var(--color-text-secondary)' }}>
      Citation style
      <select
          value={format}
          onChange={(event) => setFormat(event.target.value, { userSelected: true })}
          className="text-xs px-2 py-1 rounded border"
          style={{
            background: 'var(--color-bg-tertiary)',
            borderColor: 'var(--color-border)',
            color: 'var(--color-text-secondary)',
          }}
          title="Citation style used to render suggested alternatives"
      >
        {CITATION_STYLES.map(style => (
            <option key={style.id} value={style.id}>{style.label}</option>
        ))}
        {customs.length > 0 && (
            <optgroup label="Custom">
              {customs.map(style => (
                  <option key={style.id} value={`custom:${style.id}`}>
                    {style.label || style.id}
                  </option>
              ))}
            </optgroup>
        )}
      </select>
    </label>
  )
}

/**
 * Inline "Removed (N) — Undo" strip rendered above the references list.
 * Undo restores the original saved reference without starting verification.
 */
function RemovedRefsStrip({ removedRefs, busyKey, onRestore, onClear }) {
  if (!removedRefs || removedRefs.length === 0) return null
  // Clear is purely local; only Undo needs an editable check.
  const restoring = !!busyKey || !onRestore
  return (
      <div
          className="px-4 py-2 border-t text-xs flex items-center gap-2 flex-wrap"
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
        — click Undo to put the original reference back.
      </span>
        <div className="flex flex-wrap gap-1.5 ml-auto">
          {removedRefs.slice(0, 6).map(snap => {
            const label = (snap.title || snap.doi || snap.arxiv_id || '(untitled)').toString()
            const short = label.length > 48 ? `${label.slice(0, 48)}…` : label
            return (
                <button
                    key={snap._stashKey}
                    onClick={() => onRestore?.(snap)}
                    disabled={restoring}
                    className="px-2 py-0.5 rounded-md"
                    style={{
                      border: '1px solid var(--color-border)',
                      background: 'var(--color-bg-primary)',
                      color: 'var(--color-text-secondary)',
                      opacity: restoring ? 0.6 : 1,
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
              onClick={onClear}
              className="px-2 py-0.5 rounded-md"
              style={{
                border: '1px solid transparent',
                background: 'transparent',
                color: 'var(--color-text-muted)',
              }}
              title="Hide the undo list for this view"
          >
            Clear
          </button>
        </div>
      </div>
  )
}
