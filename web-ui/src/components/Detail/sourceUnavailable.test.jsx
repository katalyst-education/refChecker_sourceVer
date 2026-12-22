import { readFileSync } from 'node:fs'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import cases from '../../../../tests/fixtures/source_unavailable_cases.json'
import { exportResultsAsCsv, exportResultsAsJsonl, exportResultsAsMarkdown, exportResultsAsPlainText } from '../../utils/formatters'
import { isSourceUnavailableReference } from '../../utils/referenceStatus'
import { describeCheck, summarizeBatch, summarizeCheck } from '../Start/checkSummary'
import DetailCard from './card/DetailCard'
import { bannerFor, buildDetailRows } from './detailModel'
import TitleBar from './TitleBar'

afterEach(cleanup)

const finding = reason => ({ error_type: 'unverified', error_details: 'Paper not found by any checker', verification_reason: reason })
const unavailable = (n = 1) => ({ ref_uid: 'u' + n, title: 'Unanswered ' + n, status: 'unverified', errors: [finding('provider_failure')], warnings: [], suggestions: [] })
const notFound = { ref_uid: 'n1', title: 'Missing', status: 'unverified', errors: [finding('no_match')], warnings: [], suggestions: [] }
const verified = { ref_uid: 'v1', title: 'Found', status: 'verified', errors: [], warnings: [], suggestions: [] }
const NOT_FOUND_TEXT = ' The paper was not found in any of the searched databases.'

describe('references whose source did not answer', () => {
  // tests/unit/test_source_unavailable_status.py reads the same cases.
  it.each(cases)('derives it like the backend: $name', ({ reference, unavailable: expected }) => {
    expect(isSourceUnavailableReference(reference)).toBe(expected)
  })

  it('are provisional only while the check runs', () => {
    const running = buildDetailRows([unavailable(), notFound, verified], { inProgress: true })
    expect(running.map(row => row.provisional)).toEqual([true, false, false])
    const finished = buildDetailRows([unavailable(), notFound, verified], { isComplete: true })
    expect(finished.map(row => row.provisional)).toEqual([false, false, false])
    expect(finished.map(row => row.status)).toEqual(['unverified', 'unverified', 'verified'])
    const [failed] = buildDetailRows([unavailable()], { isComplete: false, inProgress: false })
    expect(failed.provisional).toBe(false)
  })

  it('read "Source unavailable" instead of "not found"', () => {
    const [running] = buildDetailRows([unavailable()], { inProgress: true })
    expect(bannerFor(running)).toEqual({ strong: 'Source unavailable.', text: ' A source did not answer. This reference is checked again before the check ends.' })
    const [finished, missing] = buildDetailRows([unavailable(), notFound], { isComplete: true })
    expect(bannerFor(finished)).toEqual({ strong: 'Source unavailable.', text: ' A source did not answer, so this reference could not be checked.' })
    expect(bannerFor(missing)).toEqual({ strong: 'Could not verify.', text: NOT_FOUND_TEXT })
  })

  it('carry the chip "Vorläufig" on the card while the check runs', () => {
    const [row] = buildDetailRows([unavailable()], { inProgress: true })
    render(<DetailCard row={row} format="ieee" actions={{ on: {} }} />)
    expect(screen.getByText('Vorläufig')).toBeInTheDocument()
    expect(screen.getByText('Source unavailable.')).toBeInTheDocument()
  })

  it('carry no chip once the check is complete', () => {
    const [row, missing] = buildDetailRows([unavailable(), notFound], { isComplete: true })
    const { unmount } = render(<DetailCard row={row} format="ieee" actions={{ on: {} }} />)
    expect(screen.queryByText('Vorläufig')).not.toBeInTheDocument()
    expect(screen.getByText('Source unavailable.')).toBeInTheDocument()
    expect(screen.queryByText(NOT_FOUND_TEXT.trim())).not.toBeInTheDocument()
    unmount()
    render(<DetailCard row={missing} format="ieee" actions={{ on: {} }} />)
    expect(screen.queryByText('Vorläufig')).not.toBeInTheDocument()
    expect(screen.getByText(NOT_FOUND_TEXT.trim())).toBeInTheDocument()
  })
})

describe('references whose cited page could not be read', () => {
  const NOT_REQUESTED = 'The cited page was not requested while its website limits requests (HTTP 429).'
  const LIMITED = 'The website limits requests (HTTP 429). Cited URL: https://site.example/a. Paper not found by any checker'
  const row = (issue, options = { isComplete: true }) => buildDetailRows([{
    ref_uid: 'p1', title: 'Cited page', status: 'unverified', warnings: [], suggestions: [],
    errors: [{ error_type: 'unverified', ...issue }],
  }], options)[0]

  it('name the reason the page gave instead of a missing paper', () => {
    const limited = row({ verification_reason: 'url_access_failed', http_status: 429, error_details: LIMITED })
    expect(bannerFor(limited)).toEqual({ strong: 'Could not verify.', text: ' ' + LIMITED })
    render(<DetailCard row={limited} format="ieee" actions={{ on: {} }} />)
    expect(screen.getByText(LIMITED)).toBeInTheDocument()
    expect(screen.queryByText(NOT_FOUND_TEXT.trim())).not.toBeInTheDocument()
  })

  it.each([
    NOT_REQUESTED,
    NOT_REQUESTED + ' Paper not found by any checker',
    'The cited page was not requested while OpenReview limits requests (HTTP 429). Paper not found by any checker',
  ])('say that the page was not requested: %s', details => {
    const issue = { verification_reason: 'provider_failure', error_details: details }
    expect(bannerFor(row(issue))).toEqual({ strong: 'Source unavailable.', text: ' ' + details })
    const recheck = details + (details.endsWith('.') ? '' : '.') + ' This reference is checked again before the check ends.'
    expect(bannerFor(row(issue, { inProgress: true }))).toEqual({ strong: 'Source unavailable.', text: ' ' + recheck })
  })

  it('keep the general sentence when no reason is stored', () => {
    expect(bannerFor(row({ verification_reason: 'url_access_failed' })).text).toBe(NOT_FOUND_TEXT)
    expect(bannerFor(row({ verification_reason: 'timeout', error_details: 'Verification timed out.' })).text)
      .toBe(' A source did not answer, so this reference could not be checked.')
  })

  it.each(['utils/web_access_errors.py', 'checkers/enhanced_hybrid_checker.py'])('starts like the backend text in %s', file => {
    expect(readFileSync('../src/refchecker/' + file, 'utf8')).toContain('The cited page was not requested while ')
  })
})

describe('status line of a running check', () => {
  const counts = { verified: 3, warning: 0, error: 0 }
  const renderTitle = progress => render(<TitleBar fileName="paper.pdf" total={5} counts={counts} inProgress progress={progress} />)

  it('says how many references will be checked again', () => {
    renderTitle({ processed: 3, total: 5, provisional: 2 })
    expect(screen.getByRole('status')).toHaveTextContent('Checking reference 4 of 5 · 3 verified so far · 2 references will be checked again')
  })

  it('says how many references are checked again once every reference has a result', () => {
    renderTitle({ processed: 5, total: 5, provisional: 1 })
    expect(screen.getByRole('status')).toHaveTextContent('Checking 1 reference again, a source did not answer · 3 verified so far')
  })

  it('stays as it was without such references', () => {
    renderTitle({ processed: 3, total: 5, provisional: 0 })
    expect(screen.getByRole('status')).toHaveTextContent(/^Checking reference 4 of 5 · 3 verified so far$/)
  })
})

describe('Recent checks', () => {
  const check = (results, status = 'completed') => summarizeCheck({ id: 7, status, total_refs: results.length, results })

  it('does not count unavailable sources as references that likely do not exist', () => {
    const summary = check([unavailable(1), unavailable(2), verified])
    expect([summary.unverified, summary.sourceUnavailable, summary.counts.unverified]).toEqual([2, 2, 2])
    expect(describeCheck(summary)).toEqual({ tone: 'neutral', headline: '2 references could not be checked.', detail: 'Source unavailable · 1 verified' })
  })

  it('counts only the references no database holds', () => {
    const summary = check([unavailable(), notFound, verified])
    expect(describeCheck(summary)).toEqual({ tone: 'missing', headline: '1 reference likely doesn’t exist.', detail: '1 verified · 1 reference with source unavailable' })
  })

  it('keeps the wording for checks without unavailable sources', () => {
    expect(describeCheck(check([notFound, notFound, verified]))).toEqual({ tone: 'missing', headline: '2 references likely don’t exist.', detail: '1 verified' })
  })

  it('counts documents with missing references in a batch without the unavailable ones', () => {
    const batch = summarizeBatch([check([unavailable(), verified]), check([notFound, unavailable(2)])])
    expect([batch.unverified, batch.sourceUnavailable, batch.documentsMissing]).toEqual([3, 2, 1])
    expect(describeCheck(batch, { batch: true }).headline).toBe('1 reference likely doesn’t exist.')
  })

  it('only promises a retry for the unavailable references in still-running documents', () => {
    const batch = summarizeBatch([check([unavailable(), verified]), check([unavailable(2)], 'in_progress')])
    expect(describeCheck(batch, { batch: true }).detail).toContain('1 reference to check again')
    expect(describeCheck(batch, { batch: true }).detail).toContain('1 reference with source unavailable')
  })
})

it.each([exportResultsAsCsv, exportResultsAsJsonl, exportResultsAsMarkdown, exportResultsAsPlainText])(
  '%s only uses not-found language for a source that answered', exportReport => {
    const report = exportReport({ stats: { total_refs: 2, unverified_count: 2 }, references: [unavailable(), notFound] })
    expect(report.match(/Source unavailable/g)).toHaveLength(1)
    expect(report.match(/Paper not found by any checker/g)).toHaveLength(1)
    expect(report).not.toContain('Vorläufig')
  },
)
