import { useEffect, useRef, useState, useCallback, useMemo } from 'react'
import InputSection from './InputSection'
import StatusSection from './StatusSection'
import StatsSection from './StatsSection'
import ReferenceList from './ReferenceList'
import CorrectionsView from './CorrectionsView'
import PdfReviewWorkspace from './PdfReviewWorkspace'
import OnboardingBanner from './OnboardingBanner'
import StartPage from '../Start/StartPage'
import CheckDetail from '../Detail/CheckDetail'
import RouteError from '../common/RouteError'
import GlobalDropZone from './GlobalDropZone'
import ReferenceLibrary from '../Library/ReferenceLibrary'
import BatchSummaryView from './BatchSummaryView'
import HealthBadge from './HealthBadge'
import { DatabaseCoverageNotice } from '../DatabaseAvailability/DatabaseAvailability'
import RetractionResults from './RetractionResults'
import CitationIntegrity from './CitationIntegrity'
import { useSettingsStore } from '../../stores/useSettingsStore'
import { useCheckStore } from '../../stores/useCheckStore'
import { useHistoryStore } from '../../stores/useHistoryStore'
import { useShallow } from 'zustand/react/shallow'
import { savedCheckReferences } from '../../utils/scanReferences'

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
 * Main panel containing input, status, stats, and references
 * All checks are treated as peers - no special handling for "current" vs "history"
 */
export default function MainPanel({ checkNavigation = 0, uploadFolder, onCancelFolderUpload, onFolderUploadStarted, view, onViewChange, onStartCheck }) {
  const mainRef = useRef(null)
  const contentRef = useRef(null)
  const [showScrollTop, setShowScrollTop] = useState(false)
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
    statusMessage: checkStoreStatusMessage,
    clearStatusFilter,
  } = useCheckStore(useShallow(s => ({
    status: s.status,
    references: s.references,
    stats: s.stats,
    currentCheckId: s.currentCheckId,
    providerHealth: s.providerHealth,
    statusMessage: s.statusMessage,
    clearStatusFilter: s.clearStatusFilter,
  })))
  const { selectedCheck, selectedCheckId, isLoadingDetail, detailError, detailErrorStatus, selectedBatchId, backToBatch, selectCheck } = useHistoryStore()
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
  // - No selection: show input, even when another check runs or has failed
  const isViewingCheck = selectedCheckId !== null && selectedCheckId !== -1
  // v0.7.45: batch summary view takes over the main panel when a batch
  // row is selected from the sidebar. Per-paper drill-in keeps the
  // standard check view but adds a "← Back to batch" link at the top.
  const isViewingBatch = selectedBatchId != null && selectedCheckId == null

  // Clear status filter when switching views
  useEffect(() => {
    clearStatusFilter()
  }, [selectedCheckId, clearStatusFilter])

  // Return to the checks view when opening the start form from a folder.
  useEffect(() => {
    if (uploadFolder || checkNavigation > 0) setGlobalView(null)
    if (!uploadFolder && checkNavigation > 0) mainRef.current?.focus()
  }, [checkNavigation, uploadFolder, setGlobalView])

  // The start page (input card + Recent checks) replaces the check view.
  const showStart = (!!uploadFolder || !isViewingCheck) && globalView !== 'seen' && !isViewingBatch
  
  // Show content when viewing any check
  const showContent = isViewingCheck

  // Unified data source - all checks treated equally
  // Source from selectedCheck for ANY selected check (current or not)
  // Fall back to checkStore only if selectedCheck isn't loaded yet for current check
  const isCurrentCheck = selectedCheckId === currentCheckId
  const hasSelectedCheckData = selectedCheck && selectedCheck.id === selectedCheckId
  const referenceLists = hasSelectedCheckData ? selectedCheck.reference_lists || [] : []
  const canReviewDocument = hasSelectedCheckData && selectedCheckId > 0 && selectedCheck.status === 'completed'
  const useLiveCheckStore = isCurrentCheck && (
    checkStoreStatus === 'checking' || checkStoreStatus === 'in_progress'
  )
  
  // Determine status
  const displayStatus = hasSelectedCheckData 
    ? selectedCheck.status 
    : (isCurrentCheck ? checkStoreStatus : 'idle')
  
  const isInProgress = displayStatus === 'in_progress' || displayStatus === 'checking'
  const isComplete = displayStatus === 'completed' || displayStatus === 'cancelled'
  const scanDatabaseRows = useCheckStore(s => isInProgress ? s.databaseProgress[selectedCheckId]?.rows : undefined)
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
    const withDatabaseProgress = ref => {
      const progress = scanDatabaseRows?.get(ref.ref_uid)
      if (!isInProgress || !['pending', 'checking'].includes(ref.status)) return ref
      return progress || ref.status === 'checking'
        ? { ...ref, scan_checking: true, scan_database_progress: progress } : ref
    }
    // Current check: use live WebSocket data from checkStore
    if (useLiveCheckStore && checkStoreRefs && checkStoreRefs.length > 0) {
      return isInProgress ? checkStoreRefs.map(withDatabaseProgress) : checkStoreRefs
    }
    
    // Other checks or current check without live data: use selectedCheck
    // Remap to 0-based indices since backend may send 1-based indices
    const saved = hasSelectedCheckData ? savedCheckReferences(selectedCheck) : null
    if (saved) {
      return saved.map((ref, idx) => withDatabaseProgress({
        ...ref,
        index: idx  // Override with 0-based index
      }))
    }
    
    return []
  }, [useLiveCheckStore, checkStoreRefs, hasSelectedCheckData, selectedCheck, scanDatabaseRows, isInProgress])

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


  const showDetail = showContent && globalView !== 'seen' && !isViewingBatch
  const showLibrary = globalView === 'seen'
  // "Last seen in" leaves the library and opens that check.
  const openLibraryCheck = (checkId) => { selectCheck?.(checkId, { force: true }); setGlobalView(null) }
  const viewToggle = (
    <div className="flex items-center gap-2 text-xs">
      <ViewToggleButton active={globalView == null} onClick={() => setGlobalView(null)}>Current check</ViewToggleButton>
      <ViewToggleButton active={globalView === 'seen'} onClick={() => setGlobalView('seen')}
        title="Every reference SourceVerifier has ever verified, across all checks">Seen References (library)</ViewToggleButton>
    </div>
  )

  return (
    <main 
      ref={mainRef}
      aria-label="SourceVerifier check workspace"
      tabIndex={-1}
      className="flex-1 relative"
      style={{ backgroundColor: showStart || showDetail || showLibrary ? 'var(--sv-bg)' : 'var(--color-bg-primary)', overflowY: 'scroll' }}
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
      ) : showDetail && detailError ? (
        <RouteError check status={detailErrorStatus} onBack={onStartCheck} />
      ) : showDetail && isLoadingDetail && !hasSelectedCheckData ? (
        <p className="sv-detail__loading" role="status"><span className="sv-dspinner" aria-hidden="true" /> Loading check…</p>
      ) : showDetail ? (
        <CheckDetail
          key={selectedCheckId}
          checkId={selectedCheckId}
          references={displayRefs}
          stats={displayStats}
          isComplete={isComplete}
          inProgress={isInProgress}
          statusMessage={useLiveCheckStore ? checkStoreStatusMessage : ''}
          status={displayStatus}
          failureClass={hasSelectedCheckData ? selectedCheck.failure_class : null}
          loading={isLoadingDetail}
          lists={referenceLists}
          fileName={(hasSelectedCheckData && selectedCheck.original_filename) || displayPaperTitle || displayPaperSource || 'Check'}
          sourceType={hasSelectedCheckData ? selectedCheck.source_type : null}
          paperSource={(hasSelectedCheckData && selectedCheck.original_filename) || displayPaperSource}
          canReviewDocument={canReviewDocument}
          notices={<>
            {!viewControlled && viewToggle}
            {selectedBatchId && (
              <button type="button" onClick={backToBatch} className="no-hover-fx sv-title__back" title="Return to the batch summary">
                ← Back to batch
              </button>
            )}
            <DatabaseCoverageNotice snapshot={(hasSelectedCheckData ? selectedCheck.provider_health : null) ?? (isCurrentCheck ? checkStoreProviderHealth : null)} />
            {hasSelectedCheckData && displayStatus === 'completed' && (
              <>
                <RetractionResults key={'ret-' + selectedCheckId} checkId={selectedCheckId} references={selectedCheck.results} />
                <CitationIntegrity key={'cite-' + selectedCheckId} checkId={selectedCheckId} report={selectedCheck.citation_order} />
              </>
            )}
          </>}
          legacy={{
            corrections: <CorrectionsView references={displayRefs} isCheckComplete={isComplete} />,
            document: canReviewDocument && <PdfReviewWorkspace key={selectedCheckId} checkId={selectedCheckId} references={displayRefs}
              sourceType={selectedCheck.source_type} paperSource={selectedCheck.original_filename || displayPaperSource} />,
            classic: activeList => <ReferenceList references={displayRefs} isLoading={isLoadingDetail} isCheckComplete={isComplete}
              referenceLists={referenceLists} activeList={activeList} />,
            details: <div className="space-y-4">
              <StatusSection reextraction={{ references: displayRefs, disabled: !isComplete }} />
              <StatsSection stats={displayStats} isComplete={isComplete} references={displayRefs} paperTitle={displayPaperTitle}
                paperSource={displayPaperSource} videoKey={'statvid-' + selectedCheckId} healthBadge={<HealthBadge references={displayRefs} />} />
            </div>,
          }}
        />
      ) : showLibrary ? (
        <>
          {!viewControlled && <div className="max-w-4xl mx-auto px-4 pt-4 lg:px-6">{viewToggle}</div>}
          <ReferenceLibrary onOpenCheck={openLibraryCheck} onStartCheck={onStartCheck ?? (() => setGlobalView(null))} />
        </>
      ) : (
      <div ref={contentRef} className="max-w-4xl mx-auto p-4 space-y-4 lg:p-6 lg:space-y-6">
        {!uploadFolder && !viewControlled && viewToggle}
        {isViewingBatch ? <BatchSummaryView /> : null}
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


