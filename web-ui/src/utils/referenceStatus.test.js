import { describe, expect, it } from 'vitest'
import {
  applyStatusFilter,
  buildReferenceSummary,
  computeReferenceStats,
  getEffectiveReferenceStatus,
  isWebsiteVerifiedReference,
} from './referenceStatus'

describe('referenceStatus', () => {
  it('uses error, warning, suggestion, and verification precedence', () => {
    expect(getEffectiveReferenceStatus({ status: 'verified', errors: [{ error_type: 'title' }], warnings: [] }, true)).toBe('error')
    expect(getEffectiveReferenceStatus({ status: 'verified', errors: [], warnings: [{}] }, true)).toBe('warning')
    expect(getEffectiveReferenceStatus({ status: 'verified', errors: [], warnings: [], suggestions: [{}] }, true)).toBe('suggestion')
    expect(getEffectiveReferenceStatus({ status: 'unverified', errors: [], warnings: [] }, true)).toBe('unverified')
  })

  it('keeps an unfound reference unverified even when it carries a warning', () => {
    // Refs 1, 2, 143, 145 and 146 of the 262-reference run: searched, found
    // nowhere, and shown only as "drafting note" warnings.
    expect(getEffectiveReferenceStatus({
      status: 'unverified',
      errors: [{ error_type: 'unverified', error_details: 'Paper not found by any checker' }],
      warnings: [{ error_type: 'citation_drafting_note' }],
    })).toBe('unverified')
    expect(getEffectiveReferenceStatus({
      status: 'error',
      errors: [{ error_type: 'unverified' }, { error_type: 'author' }],
      warnings: [{ error_type: 'citation_drafting_note' }],
    })).toBe('error')
  })

  it('counts an unfound reference with a note once, like the history counters', () => {
    // The same rows and sums as tests/unit/test_reference_status_definition.py:
    // GET /api/history counts with effective_reference_status in
    // backend/reference_status.py, which this file mirrors.
    const unfound = { status: 'unverified', errors: [{ error_type: 'unverified' }] }
    const references = [
      { ...unfound, warnings: [{ error_type: 'citation_drafting_note' }] },
      { status: 'warning', errors: [], warnings: [{ error_type: 'doi' }] },
      { status: 'verified' },
    ]
    expect(computeReferenceStats(references, true)).toMatchObject({
      verified: 1, withErrors: 0, withWarnings: 1, withSuggestions: 0, withUnverified: 1, warningsCount: 2,
    })
    expect(getEffectiveReferenceStatus({ ...unfound, suggestions: [{ suggestion_type: 'arxiv' }] }, true)).toBe('unverified')
    expect(getEffectiveReferenceStatus({ status: 'warning', errors: [], warnings: [] }, true)).toBe('verified')
  })

  it('recognizes a website-grounded verified reference', () => {
    const reference = {
      status: 'verified',
      matched_database: 'website',
      authoritative_urls: [{ type: 'verified_url', url: 'https://example.org/source' }],
    }
    expect(isWebsiteVerifiedReference(reference)).toBe(true)
    expect(getEffectiveReferenceStatus(reference, true)).toBe('website_verified')
  })

  it('derives display buckets and inclusive issue totals', () => {
    const references = [
      { status: 'verified', errors: [], warnings: [], suggestions: [] },
      { status: 'error', errors: [{ error_type: 'title' }, { error_type: 'unverified' }], warnings: [{}], suggestions: [] },
      { status: 'warning', errors: [], warnings: [{}], suggestions: [] },
      { status: 'unverified', errors: [{ error_type: 'unverified' }], warnings: [], suggestions: [] },
    ]
    expect(computeReferenceStats(references, true)).toMatchObject({
      totalProcessed: 4,
      verified: 1,
      withErrors: 1,
      withWarnings: 1,
      withUnverified: 1,
      errorsCount: 1,
      warningsCount: 2,
    })
    const summary = buildReferenceSummary({ references, isComplete: true })
    expect(summary.references.unverified).toBe(1)
    expect(summary.issues.unverified).toBe(2)
  })

  it('builds a bounded summary and falls back to stored counts without rows', () => {
    const summary = buildReferenceSummary({
      stats: {
        total_refs: 4,
        processed_refs: 5,
        verified_count: 1,
        refs_with_errors: 1,
        refs_with_warnings_only: 1,
        unverified_count: 1,
      },
      references: [],
      isComplete: true,
    })
    expect(summary.totalRefs).toBe(5)
    expect(summary.processedRefs).toBe(5)
    expect(summary.progressPercent).toBe(100)
    expect(summary.references).toEqual({ verified: 1, errors: 1, warnings: 1, suggestions: 0, unverified: 1 })
  })

  it('filters errors and abstentions explicitly', () => {
    const references = [
      { index: 1, status: 'verified', errors: [], warnings: [] },
      {
        index: 4,
        status: 'verified',
        verified_via_website: true,
        matched_database: 'Web page',
        authoritative_urls: [{ type: 'verified_url', url: 'https://example.org/reference' }],
        errors: [],
        warnings: [],
      },
      { index: 2, status: 'error', errors: [{ error_type: 'title' }], warnings: [] },
      { index: 3, status: 'unverified', errors: [{ error_type: 'unverified' }], warnings: [] },
    ]
    expect(applyStatusFilter(references, ['verified'], true).map(ref => ref.index)).toEqual([1, 4])
    expect(applyStatusFilter(references, ['error'], true).map(ref => ref.index)).toEqual([2])
    expect(applyStatusFilter(references, ['unverified'], true).map(ref => ref.index)).toEqual([3])
  })
})
