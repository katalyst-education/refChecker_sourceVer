import { useEffect, useRef, useState, useCallback, useMemo } from 'react'
import InputSection from './InputSection'
import StatusSection from './StatusSection'
import StatsSection from './StatsSection'
import ReferenceList from './ReferenceList'
import ReferenceListControls from './ReferenceListControls'
import CorrectionsView from './CorrectionsView'
import PdfReviewWorkspace from './PdfReviewWorkspace'
import OnboardingBanner from './OnboardingBanner'
import StartPage from '../Start/StartPage'
import GlobalDropZone from './GlobalDropZone'
import SeenReferencesView from './SeenReferencesView'
import BatchSummaryView from './BatchSummaryView'
import HealthBadge from './HealthBadge'
import { DatabaseCoverageNotice } from '../DatabaseAvailability/DatabaseAvailability'
import RetractionResults from './RetractionResults'
import CitationIntegrity from './CitationIntegrity'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useStyleStore } from '../../stores/useStyleStore'
import { useShallow } from 'zustand/react/shallow'
import { applyStatusFilter, getReviewList } from '../../utils/referenceStatus'
import { CITATION_STYLE_DEFAULTS, filterIssuesForStyle } from '../../utils/formatters'
import { classifyCorrectionReference, hasActionableCorrection } from '../../utils/correctionUtils'

/**
 * Segmented toggle for the panel-level view switch (Current check / Seen
 * References). Hover is applied via JS handlers rather than CSS `:hover`
 * because the themed colors are inline styles, which always beat a
 * stylesheet rule.
 */
function ViewToggleButton({ active, onClick, title, children }) {
  const [hover, setHover] = useState(false)
  return (
    <button
      type="button"
      onClick={onClick}
      title={title}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      className="px-2 py-1 rounded border transition-colors"
      style={{
        borderColor: active || hover ? 'var(--color-accent, #3b82f6)' : 'var(--color-border)',
        color: active || hover ? 'var(--color-accent, #3b82f6)' : 'var(--color-text-secondary)',
        backgroundColor: active || hover ? 'var(--color-bg-secondary)' : 'transparent',
        fontWeight: active ? 600 : 400,
        cursor: 'pointer',
      }}
    >{children}</button>
  )
}

/**
 * A results-strip tab. Hovering an inactive tab previews the active
 * treatment (accent text + a faint accent underline) so it reads as
 * clickable. The generic background tint from the global hover baseline is
 * suppressed (`no-hover-fx`) to keep the tab strip clean.
 */
function ResultsTabButton({ active, onClick, label, count }) {
  const [hover, setHover] = useState(false)
  const accent = 'var(--color-accent, #3b82f6)'
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      onClick={onClick}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      className="no-hover-fx min-w-0 max-w-full break-words px-3 py-1.5 text-sm font-medium transition-colors"
      style={{
        color: active || hover ? accent : 'var(--color-text-secondary)',
        borderBottom: active
          ? `2px solid ${accent}`
          : hover
            ? '2px solid var(--color-accent-muted, rgba(16,163,127,0.35))'
            : '2px solid transparent',
        marginBottom: '-1px',
        cursor: 'pointer',
      }}
    >
      {label}
      {count != null && (
        <span
          className="ml-1.5 text-xs px-1.5 py-0.5 rounded-full transition-colors"
          style={{
            backgroundColor: active
              ? 'var(--color-accent-muted, rgba(59,130,246,0.15))'
              : 'var(--color-bg-tertiary)',
            color: active || hover ? accent : 'var(--color-text-secondary)',
          }}
        >
          {count}
        </span>
      )}
    </button>
  )
}

/**
 * Main panel containing input, status, stats, and references
 * All checks are treated as peers - no special handling for "current" vs "history"
 */
export default function MainPanel({ checkNavigation = 0, uploadFolder, onCancelFolderUpload, onFolderUploadStarted, view, onViewChange }) {
  const mainRef = useRef(null)
  const contentRef = useRef(null)
  const [showScrollTop, setShowScrollTop] = useState(false)
  const [checkTab, setCheckTab] = useState('references')
  const [reviewTab, setReviewTab] = useState(null)
  // 'seen' | null — overrides per-check views. The shell header controls it
  // when `view` is passed; otherwise the panel keeps its own toggle.
  const viewControlled = view !== undefined
  const [ownView, setOwnView] = useState(null)
  const panelView = viewControlled ? view : ownView
  const viewPropsRef = useRef({ viewControlled, view, onViewChange })
  viewPropsRef.current = { viewControlled, view, onViewChange }
  const setGlobalView = useCallback((next) => {
    const current = viewPropsRef.current
    if (!current.viewControlled) setOwnView(next)
    else if (next !== current.view) current.onViewChange?.(next)
  }, [])
  const globalView = uploadFolder ? null : panelView

  const {
    status: checkStoreStatus,
    references: checkStoreRefs,
    stats: checkStoreStats,
    currentCheckId,
    providerHealth: checkStoreProviderHealth,
    clearStatusFilter,
    statusFilter,
  } = useCheckStore(useShallow(s => ({
    status: s.status,
    references: s.references,
    stats: s.stats,
    currentCheckId: s.currentCheckId,
    providerHealth: s.providerHealth,
    clearStatusFilter: s.clearStatusFilter,
    statusFilter: s.statusFilter,
  })))
  const { selectedCheck, selectedCheckId, isLoadingDetail, selectedBatchId, backToBatch } = useHistoryStore()
  // Subscribe so the tab badges re-evaluate the style-aware corrections
  // count whenever the user flips the citation style dropdown.
  const { activeStyle, activeStyleOptions } = useStyleStore(useShallow(s => ({
    activeStyle: s.format,
    activeStyleOptions: s.styleOptions,
  })))
  const activeStyleDefaults = CITATION_STYLE_DEFAULTS[activeStyle] || {}
  const activeEffectiveOptions = {
    max_authors: activeStyleOptions.max_authors ?? activeStyleDefaults.max_authors,
    et_al_threshold: activeStyleOptions.et_al_threshold ?? activeStyleDefaults.et_al_threshold,
    include_url: activeStyleOptions.include_url ?? activeStyleDefaults.include_url,
  }

  // Track scroll position to show/hide scroll-to-top button
  useEffect(() => {
    const mainElement = mainRef.current
    if (!mainElement) return

    const handleScroll = () => {
      setShowScrollTop(mainElement.scrollTop > 300)
    }

    mainElement.addEventListener('scroll', handleScroll, { passive: true })
    return () => mainElement.removeEventListener('scroll', handleScroll)
  }, [])


  // Scroll to top handler
  const scrollToTop = useCallback(() => {
    mainRef.current?.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  // Determine what to display:
  // - selectedCheckId === -1: "New SourceVerify" placeholder -> show input form
  // - selectedCheckId is set: show that check's data from selectedCheck
  // - No selection but check running: show input (shouldn't happen normally)
  const isNewRefcheckSelected = selectedCheckId === -1
  const isViewingCheck = selectedCheckId !== null && selectedCheckId !== -1
  // v0.7.45: batch summary view takes over the main panel when a batch
  // row is selected from the sidebar. Per-paper drill-in keeps the
  // standard check view but adds a "← Back to batch" link at the top.
  const isViewingBatch = selectedBatchId != null && selectedCheckId == null

  // Clear status filter when switching views
  useEffect(() => {
    clearStatusFilter()
  }, [selectedCheckId, clearStatusFilter])

  // Show input when "New SourceVerify" is selected OR no check and idle
  useEffect(() => {
    if (uploadFolder || checkNavigation > 0) setGlobalView(null)
    if (!uploadFolder && checkNavigation > 0) mainRef.current?.focus()
  }, [checkNavigation, uploadFolder, setGlobalView])

  const showInput = !!uploadFolder || isNewRefcheckSelected || (!isViewingCheck && checkStoreStatus === 'idle')
  // The start page (input card + Recent checks) replaces the check view.
  const showStart = showInput && globalView !== 'seen' && !isViewingBatch
  
  // Show content when viewing any check
  const showContent = isViewingCheck

  // Unified data source - all checks treated equally
  // Source from selectedCheck for ANY selected check (current or not)
  // Fall back to checkStore only if selectedCheck isn't loaded yet for current check
  const isCurrentCheck = selectedCheckId === currentCheckId
  const hasSelectedCheckData = selectedCheck && selectedCheck.id === selectedCheckId
  const referenceLists = hasSelectedCheckData ? selectedCheck.reference_lists || [] : []
  const activeReviewList = !statusFilter.length && reviewTab && reviewTab.checkId === selectedCheckId
    ? referenceLists.find(list => list.id === reviewTab.listId) : null
  const canReviewDocument = hasSelectedCheckData && selectedCheckId > 0 && selectedCheck.status === 'completed'
  const resultsTab = activeReviewList ? `review:${activeReviewList.id}`
    : checkTab === 'document' && !canReviewDocument ? 'references' : checkTab
  const selectReviewList = useCallback(listId => {
    clearStatusFilter()
    setCheckTab('references')
    setReviewTab(listId ? { checkId: selectedCheckId, listId } : null)
  }, [clearStatusFilter, selectedCheckId])
  const setResultsTab = useCallback(key => {
    if (key.startsWith('review:')) selectReviewList(key.slice('review:'.length))
    else {
      setReviewTab(null)
      setCheckTab(key)
    }
  }, [selectReviewList])
  const useLiveCheckStore = isCurrentCheck && (
    checkStoreStatus === 'checking' || checkStoreStatus === 'in_progress'
  )
  
  // Determine status
  const displayStatus = hasSelectedCheckData 
    ? selectedCheck.status 
    : (isCurrentCheck ? checkStoreStatus : 'idle')
  
  const isInProgress = displayStatus === 'in_progress' || displayStatus === 'checking'
  const isComplete = displayStatus === 'completed' || displayStatus === 'cancelled'
  // Get paper title and source for export
  const displayPaperTitle = hasSelectedCheckData 
    ? (selectedCheck.custom_label || selectedCheck.paper_title)
    : null
  const displayPaperSource = hasSelectedCheckData 
    ? selectedCheck.paper_source 
    : null
  // Build unified references list FIRST (needed by buildStats)
  // For current check, prefer live checkStore data; for other checks, use selectedCheck
  const displayRefs = useMemo(() => {
    // Current check: use live WebSocket data from checkStore
    if (useLiveCheckStore && checkStoreRefs && checkStoreRefs.length > 0) {
      return checkStoreRefs
    }
    
    // Other checks or current check without live data: use selectedCheck
    // Remap to 0-based indices since backend may send 1-based indices
    if (hasSelectedCheckData && selectedCheck.results) {
      return selectedCheck.results.map((ref, idx) => ({
        ...ref,
        index: idx  // Override with 0-based index
      }))
    }
    
    return []
  }, [useLiveCheckStore, checkStoreRefs, hasSelectedCheckData, selectedCheck])

  // Open the tab containing the reference when following a citation from the PDF.
  const pendingReferenceFocus = useRef(null)
  useEffect(() => {
    const onFocus = event => {
      if (event.detail?.afterTabSwitch) return
      const refId = event.detail?.refId
      const reference = refId == null ? null
        : displayRefs.find(ref => String(ref.id ?? ref.index) === String(refId))
      const listId = getReviewList(reference)
      const targetTab = listId === 'automated' ? 'references' : `review:${listId}`
      if (refId != null && (globalView || resultsTab !== targetTab || statusFilter.length)) {
        pendingReferenceFocus.current = { refId, targetTab, checkId: selectedCheckId }
      }
      setGlobalView(null)
      selectReviewList(listId === 'automated' ? null : listId)
    }
    window.addEventListener('refchecker:focus-reference', onFocus)
    return () => window.removeEventListener('refchecker:focus-reference', onFocus)
  }, [displayRefs, globalView, resultsTab, statusFilter.length, selectedCheckId, selectReviewList, setGlobalView])
  useEffect(() => {
    const pending = pendingReferenceFocus.current
    if (pending && pending.checkId === selectedCheckId && resultsTab === pending.targetTab) {
      pendingReferenceFocus.current = null
      window.dispatchEvent(new CustomEvent('refchecker:focus-reference', {
        detail: { refId: pending.refId, afterTabSwitch: true },
      }))
    }
  }, [resultsTab, selectedCheckId, globalView, statusFilter.length])

  // Build unified stats
  // For current check, prefer live checkStore stats; for other checks, compute from selectedCheck
  const displayStats = useMemo(() => {
    // Current check: use live WebSocket data from checkStore
    if (useLiveCheckStore && checkStoreStats && checkStoreStats.total_refs > 0) {
      return checkStoreStats
    }
    
    if (hasSelectedCheckData) {
      const totalRefs = selectedCheck.total_refs || 0
      // For cancelled checks, processed_refs may be 0 but we have results - use results length
      const resultsCount = displayRefs?.filter(r => 
        r.status && !['pending', 'checking'].includes(r.status.toLowerCase())
      ).length || 0
      const processedRefs = selectedCheck.processed_refs ?? (isInProgress ? resultsCount : totalRefs)
      const errorsCount = selectedCheck.errors_count || 0
      const warningsCount = selectedCheck.warnings_count || 0
      const suggestionsCount = selectedCheck.suggestions_count || 0
      const unverifiedCount = selectedCheck.unverified_count || 0
      
      // Use stored refs_verified if available, otherwise calculate
      const verifiedCount = selectedCheck.refs_verified ?? selectedCheck.verified_count ?? 
        Math.max(0, (isInProgress ? processedRefs : totalRefs) - errorsCount - warningsCount - unverifiedCount)
      
      // Use stored paper-level counts if available, otherwise compute from results
      let refsWithErrors = selectedCheck.refs_with_errors
      let refsWithWarningsOnly = selectedCheck.refs_with_warnings_only
      
      // If not stored, compute from results
      if (refsWithErrors === undefined && displayRefs?.length > 0) {
        refsWithErrors = displayRefs.filter(r => 
          r.errors?.some(e => e.error_type !== 'unverified')
        ).length
      }
      if (refsWithWarningsOnly === undefined && displayRefs?.length > 0) {
        refsWithWarningsOnly = displayRefs.filter(r => 
          r.warnings?.length > 0 && !r.errors?.some(e => e.error_type !== 'unverified')
        ).length
      }
      
      return {
        total_refs: totalRefs,
        processed_refs: processedRefs,
        verified_count: verifiedCount,
        refs_verified: verifiedCount,
        errors_count: errorsCount,
        warnings_count: warningsCount,
        suggestions_count: suggestionsCount,
        unverified_count: unverifiedCount,
        refs_with_errors: refsWithErrors ?? 0,
        refs_with_warnings_only: refsWithWarningsOnly ?? 0,
        progress_percent: totalRefs > 0 ? (processedRefs / totalRefs) * 100 : 0,
      }
    }
    
    // Fallback to checkStore 
    if (checkStoreStats) {
      return checkStoreStats
    }
    
    // Default empty stats
    return {
      total_refs: 0,
      processed_refs: 0,
      verified_count: 0,
      refs_verified: 0,
      errors_count: 0,
      warnings_count: 0,
      suggestions_count: 0,
      unverified_count: 0,
      refs_with_errors: 0,
      refs_with_warnings_only: 0,
      progress_percent: 0,
    }
  }, [useLiveCheckStore, checkStoreStats, hasSelectedCheckData, selectedCheck, displayRefs, isInProgress])


  return (
    <main 
      ref={mainRef}
      aria-label="SourceVerifier check workspace"
      tabIndex={-1}
      className="flex-1 relative"
      style={{ backgroundColor: showStart ? 'var(--sv-bg)' : 'var(--color-bg-primary)', overflowY: 'scroll' }}
    >
      {/* Window-wide drag/drop overlay — handles both HTML5 drops AND
          Tauri's 'Open With → SourceVerifier' file-open events. */}
      <GlobalDropZone />

      {showStart ? (
        <StartPage
          onOpenCheck={() => mainRef.current?.focus()}
          onboarding={<OnboardingBanner onOpenSettings={(section) => useSettingsStore.getState().openSettings(section)} />}
          input={<InputSection key={uploadFolder?.id ?? 'regular'} uploadFolder={uploadFolder}
            onCancelFolderUpload={onCancelFolderUpload} onFolderUploadStarted={onFolderUploadStarted} />}
        />
      ) : (
      <div ref={contentRef} className={`${resultsTab === 'document' ? 'max-w-7xl' : 'max-w-4xl'} mx-auto p-4 space-y-4 lg:p-6 lg:space-y-6`}>
        {/* Global view toggle — switches the whole panel between the
            check view and the Seen References library. */}
        {!uploadFolder && !viewControlled && <div className="flex items-center gap-2 text-xs">
          <ViewToggleButton
            active={globalView == null}
            onClick={() => setGlobalView(null)}
          >Current check</ViewToggleButton>
          <ViewToggleButton
            active={globalView === 'seen'}
            onClick={() => setGlobalView('seen')}
            title="Every reference SourceVerifier has ever verified, across all checks"
          >Seen References (library)</ViewToggleButton>
        </div>}

        {globalView === 'seen' ? (
          <SeenReferencesView />
        ) : isViewingBatch ? (
          <BatchSummaryView />
        ) : (
        <>
        {/* Back-to-batch link — shown when the user drilled into a
            specific paper from a batch summary. v0.7.45. */}
        {selectedBatchId && isViewingCheck && (
          <button
            onClick={backToBatch}
            className="mb-2 text-xs px-2 py-1 rounded inline-flex items-center gap-1"
            style={{
              color: 'var(--color-accent, #3b82f6)',
              background: 'var(--color-bg-secondary)',
              border: '1px solid var(--color-border)',
            }}
            type="button"
            title="Return to the batch summary"
          >
            ← Back to batch
          </button>
        )}
        {/* Status Section */}
        {showContent && (
          <StatusSection reextraction={{ references: displayRefs, disabled: !isComplete }} />
        )}

        {showContent && (
          <DatabaseCoverageNotice snapshot={(hasSelectedCheckData ? selectedCheck.provider_health : null) ?? (isCurrentCheck ? checkStoreProviderHealth : null)} />
        )}

        {/* Reference counts and citation health */}
        {showContent && (
          <StatsSection
            stats={displayStats}
            isComplete={isComplete}
            references={displayRefs}
            paperTitle={displayPaperTitle}
            paperSource={displayPaperSource}
            videoKey={`statvid-${selectedCheckId}`}
            healthBadge={<HealthBadge references={displayRefs} />}
          />
        )}

        {showContent && hasSelectedCheckData && displayStatus === 'completed' && (
          <>
            <RetractionResults
              key={`ret-${selectedCheckId}`}
              checkId={selectedCheckId}
              references={selectedCheck.results}
            />
            <CitationIntegrity
              key={`cite-${selectedCheckId}`}
              checkId={selectedCheckId}
              report={selectedCheck.citation_order}
            />
          </>
        )}

        {showContent && (
          <div>
            <div
              className="flex flex-wrap items-end gap-1 mb-3 border-b"
              style={{ borderColor: 'var(--color-border)' }}
            >
              <div className="flex flex-1 flex-wrap items-center gap-1" role="tablist" aria-label="Results view">
              {(() => {
                // Reflect the active Summary-chip filter in the tab pill
                // counts, not just in the in-page header. The corrections
                // count must apply the SAME style filter the Summary chips
                // and Corrections view apply — otherwise a ref whose only
                // issue is a style-suppressed venue mismatch (e.g.
                // "AJNR Am J Neuroradiol") shows as "Corrections 1" while
                // the page itself reads "No corrections needed", which
                // confuses the user.
                // Count from the same style-aware reference projection used by
                // the Summary and References list. A style-suppressed issue
                // must not turn an otherwise website-verified reference into
                // an excluded error here.
                const styleFilteredRefs = displayRefs.filter(ref => getReviewList(ref) === 'automated').map(ref => {
                  const filteredErrors = filterIssuesForStyle(ref.errors, ref, activeStyle)
                  const filteredWarnings = filterIssuesForStyle(ref.warnings, ref, activeStyle)
                  if (filteredErrors === ref.errors && filteredWarnings === ref.warnings) return ref
                  return { ...ref, errors: filteredErrors, warnings: filteredWarnings }
                })
                const refsForCount = (statusFilter || []).length
                  ? applyStatusFilter(styleFilteredRefs, statusFilter, isComplete)
                  : styleFilteredRefs
                const correctionsCount = (refsForCount || []).filter((r, index) => {
                  const filteredErrors = filterIssuesForStyle(r.errors, r, activeStyle)
                  const filteredWarnings = filterIssuesForStyle(r.warnings, r, activeStyle)
                  const styleFilteredRef = {
                    ...r,
                    errors: filteredErrors,
                    warnings: filteredWarnings,
                  }
                  const tags = classifyCorrectionReference(styleFilteredRef, isComplete)
                  return tags.size > 0 && hasActionableCorrection(
                    styleFilteredRef,
                    activeStyle,
                    index,
                    activeEffectiveOptions,
                  )
                }).length
                return [
                  ['references', 'References', refsForCount.length],
                  ['corrections', 'Corrections', correctionsCount],
                  ...(canReviewDocument ? [['document', 'Document review', null]] : []),
                  ...referenceLists.map(list => [
                    `review:${list.id}`, list.name, displayRefs.filter(ref => getReviewList(ref) === list.id).length,
                  ]),
                ]
              })().map(([key, label, count]) => (
                <ResultsTabButton
                  key={key}
                  active={resultsTab === key}
                  onClick={() => setResultsTab(key)}
                  label={label}
                  count={count}
                />
              ))}
              </div>
              {hasSelectedCheckData && selectedCheckId > 0 && resultsTab !== 'document' && (
                <ReferenceListControls
                  key={`${selectedCheckId}:${activeReviewList?.id || ''}`}
                  checkId={selectedCheckId}
                  activeList={activeReviewList}
                  onSelectList={selectReviewList}
                />
              )}
            </div>
            <div style={{ display: (resultsTab === 'references' || resultsTab.startsWith('review:')) ? 'block' : 'none' }}>
              <ReferenceList
                references={displayRefs}
                isLoading={isLoadingDetail}
                isCheckComplete={isComplete}
                referenceLists={referenceLists}
                activeList={activeReviewList}
              />
            </div>
            {resultsTab === 'document' && canReviewDocument && <PdfReviewWorkspace key={selectedCheckId}
              checkId={selectedCheckId} references={displayRefs} sourceType={selectedCheck.source_type}
              paperSource={selectedCheck.original_filename || displayPaperSource} />}
            <div style={{ display: resultsTab === 'corrections' ? 'block' : 'none' }}>
              <CorrectionsView
                references={displayRefs}
                isCheckComplete={isComplete}
              />
            </div>
          </div>
        )}
        </>
        )}
      </div>
      )}

      {/* Scroll to top button — pinned to the viewport's bottom-right corner,
          but STACKED ABOVE the round debug "</>" toggle (DebugPanel.jsx, which
          sits at bottom-4 right-4 ≈ 40px tall). We share that button's right
          edge and push our bottom up past its height + a gap so the two never
          overlap. Higher z so it floats above panels. */}
      {showScrollTop && (
        <button
          onClick={scrollToTop}
          className="fixed z-50 p-2 rounded-full shadow-lg transition-all duration-200 hover:scale-110 opacity-60 hover:opacity-100"
          style={{
            backgroundColor: 'var(--color-bg-tertiary)',
            color: 'var(--color-text-secondary)',
            border: '1px solid var(--color-border)',
            // Align with the debug button's right edge (right-4 = 1rem) and
            // stack above it: debug bottom (1rem) + its height (~2.5rem) +
            // a 0.75rem gap ≈ 4.25rem, rounded to 4.5rem for clearance.
            right: '1rem',
            bottom: '4.5rem',
          }}
          title="Scroll to top"
          aria-label="Scroll to top"
        >
          <svg className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 10l7-7m0 0l7 7m-7-7v18" />
          </svg>
        </button>
      )}
    </main>
  )
}


