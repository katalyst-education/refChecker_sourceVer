import { fireEvent, render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CitationIntegrity from './CitationIntegrity'
import { contrast } from '../../test/themeContrast'

const { getCitationIntegrity, recheckCitationIntegrity } = vi.hoisted(() => ({
  getCitationIntegrity: vi.fn(), recheckCitationIntegrity: vi.fn(),
}))
vi.mock('../../utils/api', () => ({ getCitationIntegrity, recheckCitationIntegrity }))

const clean = {
  has_text: true,
  abstained: false,
  scheme: 'bracket',
  issues: [],
  badge: { label: 'consistent', color: '#22c55e' },
  counts: { total_markers: 5 },
}

const inconsistent = {
  ...clean,
  counts: { ...clean.counts, ordering_inconsistent: 1 },
  ordering: { convention: 'appearance', consistent: false, reason: 'Numbers must increase on first use.' },
  issues: [{ type: 'out_of_order', marker: '[2]', severity: 'low', detail: 'Citation [2] first appears after [3].' }],
  badge: { label: 'minor', color: '#84cc16' },
}

beforeEach(() => {
  getCitationIntegrity.mockReset()
  recheckCitationIntegrity.mockReset()
})

describe('Citation numbering results', () => {
  it('displays the report from the initial check without an action or a new request', () => {
    render(<CitationIntegrity checkId={12} report={clean} />)

    const report = screen.getByRole('region', { name: 'Citation numbering' })
    expect(within(report).getByText('No numbering issues found across 5 inline citations.')).toBeVisible()
    expect(within(report).queryByRole('button')).toBeNull()
    expect(getCitationIntegrity).not.toHaveBeenCalled()
  })

  it('shows alphabetic citation keys and their findings', () => {
    render(<CitationIntegrity checkId={12} report={{
      ...clean,
      scheme: 'alpha-key',
      ordering: { convention: 'alphabetical', consistent: true },
      issues: [{ type: 'undefined', marker: '[Knu97]', severity: 'high', detail: 'No matching reference.' }],
    }} />)

    expect(screen.queryByText(/^Scheme:/)).toBeNull()
    expect(screen.queryByText(/^Order:/)).toBeNull()
    expect(screen.getByText('consistent')).toBeVisible()
    expect(screen.getByText('[Knu97]')).toBeVisible()
    expect(screen.getByText('No matching reference.')).toBeVisible()
  })

  it.each(['appearance', 'alphabetical'])('shows neither labels nor an action for a saved consistent %s verdict', convention => {
    render(<CitationIntegrity checkId={12} report={{ ...clean, ordering: { convention, consistent: true } }} />)

    expect(screen.queryByText(/^Order:/)).toBeNull()
    expect(screen.queryByText(/^Scheme:/)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Re-check' })).toBeNull()
  })

  it.each([
    ['ordering verdict', { ...inconsistent, counts: clean.counts }, inconsistent.ordering.reason],
    ['inconsistency count', { ...inconsistent, ordering: undefined }, /citation numbers should increase/i],
  ])('shows a visible reason and action for an inconsistent %s', (_source, report, reason) => {
    render(<CitationIntegrity checkId={12} report={report} />)

    expect(screen.getByText(reason)).toBeVisible()
    expect(screen.getByText(inconsistent.issues[0].detail)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Re-check' })).toBeEnabled()
    expect(recheckCitationIntegrity).not.toHaveBeenCalled()
  })

  it.each(['undefined', 'uncited', 'duplicate', 'gap'])('offers the action for a saved %s finding, whatever the order says', async type => {
    const issue = { type, marker: '[Lum20a]', severity: 'high', detail: 'No matching reference.' }
    recheckCitationIntegrity.mockResolvedValue({ data: clean })
    render(<CitationIntegrity checkId={12} report={{
      ...clean, scheme: 'alpha-key', ordering: { convention: 'alphabetical', consistent: true }, issues: [issue],
    }} />)

    fireEvent.click(screen.getByRole('button', { name: 'Re-check' }))
    expect(await screen.findByText(/No numbering issues found/)).toBeVisible()
    expect(screen.queryByText(issue.detail)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Re-check' })).toBeNull()
  })

  it('shows the findings without the action to someone who may only read the check', () => {
    render(<CitationIntegrity checkId={12} report={inconsistent} canRecheck={false} />)

    expect(screen.getByText(inconsistent.issues[0].detail)).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Re-check' })).toBeNull()
  })

  it('offers no action for a check that is not saved yet', () => {
    render(<CitationIntegrity checkId={-1} report={inconsistent} />)

    expect(screen.queryByRole('button', { name: 'Re-check' })).toBeNull()
  })

  it('re-checks the same saved check and replaces the verdict with the server report', async () => {
    let resolve
    recheckCitationIntegrity.mockReturnValue(new Promise(done => { resolve = done }))
    const onRechecked = vi.fn()
    render(<CitationIntegrity checkId={12} report={inconsistent} onRechecked={onRechecked} />)

    fireEvent.click(screen.getByRole('button', { name: 'Re-check' }))
    expect(recheckCitationIntegrity).toHaveBeenCalledExactlyOnceWith(12)
    expect(screen.getByRole('button', { name: 'Re-check' })).toBeDisabled()
    expect(screen.getByRole('status')).toHaveTextContent('Re-checking citation numbering')
    expect(screen.getByText(inconsistent.issues[0].detail)).toBeVisible()

    resolve({ data: clean })
    expect(await screen.findByText('consistent')).toBeVisible()
    expect(screen.getByRole('status')).toHaveTextContent('Citation numbering updated.')
    expect(screen.queryByText(inconsistent.issues[0].detail)).toBeNull()
    expect(screen.queryByRole('button', { name: 'Re-check' })).toBeNull()
    expect(onRechecked).toHaveBeenCalledExactlyOnceWith(clean)
  })

  it('announces a failed re-check and leaves the saved report visible', async () => {
    const detail = 'The document text is unavailable for re-checking citation numbering.'
    recheckCitationIntegrity.mockRejectedValue({ response: { data: { detail } } })
    const onRechecked = vi.fn()
    render(<CitationIntegrity checkId={12} report={inconsistent} onRechecked={onRechecked} />)

    fireEvent.click(screen.getByRole('button', { name: 'Re-check' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(detail)
    expect(screen.getByText(inconsistent.issues[0].detail)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Re-check' })).toBeEnabled()
    expect(onRechecked).not.toHaveBeenCalled()
  })

  it('uses the themed success color instead of a stored badge color', () => {
    render(<CitationIntegrity report={clean} />)

    const badge = screen.getByText('consistent')
    expect(badge.style.color).toBe('var(--citation-numbering-success)')
    expect(screen.getByText(/No numbering issues/).style.color).toBe('var(--citation-numbering-success)')
  })

  it('explains why the numbering could not be checked', () => {
    render(<CitationIntegrity checkId={12} report={{
      ...clean, has_text: false, abstained: true, badge: { label: 'n/a' },
    }} />)

    expect(screen.getByText('The paper body is unavailable.')).toBeVisible()
  })

  it('reports mixed schemes as an abstention, not a document verdict or a clean numbering result', () => {
    render(<CitationIntegrity checkId={12} report={{
      has_text: true, abstained: true, scheme: 'mixed', abstain_reason: 'mixed citation schemes',
      badge: { label: 'n/a' }, counts: { references: 6, total_markers: 0 }, issues: [],
    }} />)

    const report = within(screen.getByRole('region', { name: 'Citation numbering' }))
    expect(report.getByText('n/a')).toBeVisible()
    expect(report.getByText('The check detected multiple citation styles and did not assess the numbering.')).toBeVisible()
    expect(report.queryByText(/No numbering issues/)).toBeNull()
    expect(getCitationIntegrity).not.toHaveBeenCalled()
  })

  it('loads older saved checks automatically', async () => {
    getCitationIntegrity.mockResolvedValue({ data: clean })
    render(<CitationIntegrity checkId={12} report={null} />)

    expect(await screen.findByText('consistent')).toBeVisible()
    expect(getCitationIntegrity).toHaveBeenCalledExactlyOnceWith(12)
  })

  it('waits for check details before requesting an older report', () => {
    render(<CitationIntegrity checkId={12} />)

    expect(screen.queryByRole('region', { name: 'Citation numbering' })).toBeNull()
    expect(getCitationIntegrity).not.toHaveBeenCalled()
  })
})

// B27: the "n/a" badge kept the stored server colour #6b7280 (4.1:1 light,
// 2.07:1 dark on the tertiary badge fill). Badge and finding colours come from
// the theme; the stored badge colours below are the server's.
describe('Citation numbering text contrast', () => {
  const issue = (severity) => ({ type: 'gap', marker: '[' + severity + ']', severity, detail: 'Synthetic finding.' })
  const reports = {
    'not applicable': { ...clean, abstained: true, abstain_reason: 'body too short', issues: [], badge: { label: 'n/a', color: '#6b7280' } },
    consistent: clean,
    'high severity': { ...clean, issues: [issue('high'), issue('low')], badge: { label: '1 undefined/critical', color: '#ef4444' } },
    'medium severity': { ...clean, issues: [issue('medium')], badge: { label: '1 issue(s)', color: '#f59e0b' },
      ordering: { convention: 'appearance', consistent: false } },
    'low severity': { ...clean, issues: [issue('low')], badge: { label: 'minor', color: '#84cc16' } },
  }
  const surfaceOf = (element) => {
    for (let node = element; node; node = node.parentElement) {
      const background = node.style?.background || node.style?.backgroundColor
      if (background) return background
    }
    return 'var(--color-bg-primary)'
  }

  it.each(Object.keys(reports))('keeps %s readable in both themes', name => {
    render(<CitationIntegrity checkId={12} report={reports[name]} />)

    const colored = [...screen.getByRole('region', { name: 'Citation numbering' }).querySelectorAll('[style*="color"]')]
      .filter(element => element.style.color && element.textContent.trim())
    expect(colored.length).toBeGreaterThan(0)
    for (const theme of ['light', 'dark']) {
      for (const element of colored) {
        expect(contrast(theme, element.style.color, surfaceOf(element)), theme + ' ' + element.textContent).toBeGreaterThanOrEqual(4.5)
      }
    }
  })
})
