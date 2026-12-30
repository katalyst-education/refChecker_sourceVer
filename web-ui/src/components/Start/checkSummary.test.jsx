import { cleanup, render, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import StatsSection from '../MainPanel/StatsSection'
import { describeCheck, relativeTime, scaleCounts, summarizeBatch, summarizeCheck } from './checkSummary'

// Ported from the former Sidebar/HistoryItem.test.jsx: Recent-checks rows must
// choose the same reference source and counts as the selected Summary.
// Buckets are exclusive (B34): a row counts once, by its effective status, so an
// error or warning that also carries an unverified marker is not unverified too.
const reference = (status, extra = {}) => ({ status, errors: [], warnings: [], suggestions: [], ...extra })
const warning = () => ({ warning_type: 'year', cited_value: 2020, actual_value: 2022 })
const unverified = () => ({ error_type: 'unverified', error_details: 'Source unavailable' })

function savedReferences() {
  return [
    ...Array.from({ length: 162 }, () => reference('verified')),
    ...Array.from({ length: 19 }, (_, i) => reference('error', {
      errors: [{ error_type: 'title', cited_value: 'Wrong work', actual_value: 'Different work' },
        ...(i < 6 ? [unverified()] : [])],
    })),
    ...Array.from({ length: 41 }, () => reference('warning', { warnings: [warning()] })),
    reference('warning', { warnings: [{ warning_type: 'title', cited: 'A study', actual_value: 'A study.' }] }),
    ...Array.from({ length: 39 }, () => reference('unverified', { errors: [unverified()] })),
  ]
}

function partialLiveReferences(padded) {
  const partial = [
    ...Array.from({ length: 17 }, () => reference('verified')),
    reference('error', { errors: [{ error_type: 'title', cited_value: 'Wrong', actual_value: 'Other' }] }),
    ...Array.from({ length: 5 }, (_, i) => reference('warning', {
      warnings: [warning()], errors: i < 2 ? [unverified()] : [],
    })),
    ...Array.from({ length: 5 }, () => reference('unverified', { errors: [unverified()] })),
  ]
  return padded ? [...partial, ...Array.from({ length: 262 - partial.length }, () => reference('pending'))] : partial
}

function savedCheck(results = savedReferences(), status = 'completed') {
  return { id: 27, paper_title: 'Saved dissertation', status, total_refs: 262,
    processed_refs: 262, refs_verified: 162, refs_with_errors: 19,
    refs_with_warnings_only: 42, unverified_count: 45, results }
}

const live = (status, padded = true) => ({ currentCheckId: 27, status, references: partialLiveReferences(padded), stats: { total_refs: 262, processed_refs: 28 } })
const counts = ({ verified, errors, warnings, unverified: missing }) => ({ verified, errors, warnings, unverified: missing })
const style = 'plaintext'

afterEach(cleanup)

describe('Recent-checks rows choose the same reference source as the selected Summary', () => {
  it.each([false, true])('uses saved completed rows when the stale live array is padded=%s', padded => {
    const summary = summarizeCheck(savedCheck(), { live: live('completed', padded), style })
    expect(counts(summary)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 39 })
    expect(summary.totalRefs).toBe(262)
    expect(summary.counts).toEqual({ error: 19, warning: 41, corrected: 0, verified: 163, unverified: 39, pending: 0 })
  })

  it.each(['checking', 'in_progress'])('preserves live data while the current check is %s', status => {
    const summary = summarizeCheck(savedCheck([], 'in_progress'), { live: live(status), selectedCheckId: 27, selectedCheck: savedCheck(), style })
    expect(counts(summary)).toEqual({ verified: 17, errors: 1, warnings: 5, unverified: 5 })
    expect([summary.processedRefs, summary.totalRefs]).toEqual([28, 262])
    expect(summary.counts.pending).toBe(234)
    expect(describeCheck(summary)).toEqual({ tone: 'progress', headline: 'Checking, 28 of 262', detail: '6 suggestions so far' })
  })

  it.each(['completed', 'cancelled', 'error'])('uses matching selected detail after terminal status %s', status => {
    const summary = summarizeCheck(savedCheck(partialLiveReferences(true), status),
      { live: live(status), selectedCheckId: 27, selectedCheck: savedCheck(savedReferences(), status), style })
    expect(counts(summary)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 39 })
  })

  it('updates completed counts after the selected detail is edited and reverified', () => {
    const item = savedCheck()
    const results = item.results.map((ref, index) => index === 162 ? reference('verified') : ref)
    const summary = summarizeCheck(item, { selectedCheckId: 27, selectedCheck: { ...item, results }, style })
    expect(counts(summary)).toEqual({ verified: 164, errors: 18, warnings: 41, unverified: 39 })
  })

  it('uses its saved history item when a different detail is selected', () => {
    const summary = summarizeCheck(savedCheck(), { selectedCheckId: 99, selectedCheck: { ...savedCheck(partialLiveReferences(true)), id: 99 }, style })
    expect(counts(summary)).toEqual({ verified: 163, errors: 19, warnings: 41, unverified: 39 })
  })

  it.each(['plaintext', 'apa', 'ieee', 'harvard', 'chicago', 'vancouver', 'bibtex', 'ris'])(
    'matches style-filtered Summary badges for %s', format => {
      const detail = savedCheck()
      const row = summarizeCheck(savedCheck(partialLiveReferences(true)), { selectedCheckId: 27, selectedCheck: detail, style: format })
      const { container } = render(<StatsSection stats={detail} references={detail.results} isComplete />)
      const summary = within(container)
      expect(summary.getByTitle(/references? fully verified/).textContent).toBe(String(row.verified))
      expect(summary.getByTitle(/references? with (an error|errors)$/).textContent).toBe(String(row.errors))
      expect(summary.getByTitle(/references? with (a warning|warnings) only/).textContent).toBe(String(row.warnings))
      expect(within(summary.getByTitle(/references? could not be verified/)).getByText(String(row.unverified))).toBeInTheDocument()
    },
  )
})

describe('persisted corrections in Recent checks', () => {
  it('uses the server marker, not the local undo snapshot or a truthy non-boolean value', () => {
    const summary = summarizeCheck(savedCheck([
      reference('verified', { correction_applied: true }),
      reference('verified', { _pre_correction: { status: 'warning' } }),
      reference('verified', { correction_applied: false, _pre_correction: { status: 'warning' } }),
      reference('verified', { correction_applied: 'true' }),
    ]))
    expect(summary.counts).toMatchObject({ corrected: 1, verified: 3 })
    expect(describeCheck(summary).detail).toBe('3 verified · 1 corrected by you')
  })

  it('keeps error, warning, unverified and pending ahead of the marker', () => {
    const summary = summarizeCheck(savedCheck([
      reference('error', { correction_applied: true, errors: [{ error_type: 'title' }] }),
      reference('warning', { correction_applied: true, warnings: [warning()] }),
      reference('unverified', { correction_applied: true, errors: [unverified()] }),
      reference('pending', { correction_applied: true }),
      reference('verified'),
    ]))
    expect(summary.counts).toEqual({ error: 1, warning: 1, corrected: 0, verified: 1, unverified: 1, pending: 1 })
    expect(summary).toMatchObject({ verified: 1, corrected: 0 })
  })
})

describe('Recent-checks rows for history rows without saved references', () => {
  // A reconciled older row: counters only, no references and no stored verified count.
  const legacy = { id: 99, status: 'completed', total_refs: 14, processed_refs: 14,
    errors_count: 1, warnings_count: 0, unverified_count: 0, refs_with_errors: 0, refs_with_warnings_only: 0, results: [] }

  it('derives the verified count like the Summary and shows it in the strip', () => {
    const summary = summarizeCheck(legacy, { style })
    expect(summary.totalRefs).toBe(14)
    expect(summary.verified).toBe(13)
    expect(summary.counts).toEqual({ error: 0, warning: 0, corrected: 0, verified: 13, unverified: 0, pending: 0 })
    expect(describeCheck(summary)).toEqual({ tone: 'good', headline: 'All good.', detail: '13 verified' })
  })

  it('keeps a stored verified count', () => {
    expect(summarizeCheck({ ...legacy, refs_verified: 11 }, { style }).verified).toBe(11)
    expect(summarizeCheck({ ...legacy, verified_count: 12 }, { style }).verified).toBe(12)
  })
})

describe('row headlines', () => {
  const base = { status: 'completed', totalRefs: 10, processedRefs: 10, verified: 10, errors: 0, warnings: 0, unverified: 0, corrected: 0 }
  it('describes the four design states', () => {
    expect(describeCheck({ ...base, verified: 33, corrected: 1, totalRefs: 34 })).toEqual({ tone: 'good', headline: 'All good.', detail: '33 verified · 1 corrected by you' })
    expect(describeCheck({ ...base, verified: 7, errors: 1, unverified: 2 })).toMatchObject({ tone: 'questions', headline: '1 question for you.', detail: '7 verified · 2 unverified' })
    expect(describeCheck({ ...base, verified: 8, unverified: 2 })).toMatchObject({ tone: 'missing', headline: '2 references likely don’t exist.' })
    expect(describeCheck({ ...base, status: 'error' })).toMatchObject({ headline: 'Check failed.' })
  })

  it('summarises batches per document', () => {
    const doc = (extra) => ({ ...base, counts: { error: 0, warning: 0, corrected: 0, verified: 10, unverified: 0, pending: 0 }, ...extra })
    const batch = summarizeBatch([doc({ unverified: 4 }), doc({ unverified: 2 }), doc(), doc(), doc(), doc()])
    expect(describeCheck(batch, { batch: true })).toEqual({ tone: 'missing', headline: '6 references likely don’t exist.', detail: 'in 2 of 6 documents · 60 verified' })
    const running = summarizeBatch([doc(), doc({ status: 'in_progress' })])
    expect(describeCheck(running, { batch: true }).headline).toBe('Checking, 1 of 2')
  })

  it.each([
    ['questions', { warnings: 2 }, '2 questions for you.', 'in 1 of 3 documents · 1 document failed'],
    ['likely missing references', { unverified: 1 }, '1 reference likely doesn’t exist.', 'in 1 of 3 documents · 1 document failed · 20 verified'],
    ['no other finding', {}, '1 document failed.', '20 verified'],
    ['a running document', { status: 'in_progress' }, 'Checking, 2 of 3', '1 document failed'],
  ])('names a failed document of a batch next to %s', (_name, extra, headline, detail) => {
    const counts = { error: 0, warning: 0, corrected: 0, verified: 10, unverified: 0, pending: 0 }
    const failed = { ...base, counts: { ...counts, verified: 0 }, status: 'error', totalRefs: 0, processedRefs: 0, verified: 0 }
    const batch = summarizeBatch([failed, { ...base, counts }, { ...base, counts, ...extra }])
    expect(describeCheck(batch, { batch: true })).toMatchObject({ headline, detail })
  })
})

describe('strip and time helpers', () => {
  it('scales long strips but keeps every status visible', () => {
    const { counts: scaled, scaled: isScaled } = scaleCounts({ error: 1, warning: 0, corrected: 0, verified: 900, unverified: 99, pending: 0 })
    expect(isScaled).toBe(true)
    expect(Object.values(scaled).reduce((a, b) => a + b, 0)).toBe(230)
    expect(scaled.error).toBe(1)
  })

  it('formats relative times and dates', () => {
    const now = Date.parse('2026-12-11T12:00:00Z')
    expect(relativeTime('2026-12-11 11:58:00', now)).toBe('2 min ago')
    expect(relativeTime('2026-12-06T09:00:00Z', now)).toBe('6 Dec')
    expect(relativeTime('2025-12-06T09:00:00Z', now)).toBe('6 Dec 2025')
    expect(relativeTime(null, now)).toBe('')
  })
})
