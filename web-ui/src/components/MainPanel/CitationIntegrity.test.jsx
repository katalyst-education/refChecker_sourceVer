import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CitationIntegrity from './CitationIntegrity'
import { contrast } from '../../test/themeContrast'

const getCitationIntegrity = vi.hoisted(() => vi.fn())
vi.mock('../../utils/api', () => ({ getCitationIntegrity }))

const clean = {
  has_text: true,
  abstained: false,
  scheme: 'bracket',
  issues: [],
  badge: { label: 'consistent', color: '#22c55e' },
  counts: { total_markers: 5 },
}

beforeEach(() => getCitationIntegrity.mockReset())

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

    expect(screen.getByText('Scheme: alpha-key')).toBeVisible()
    expect(screen.getByText('Order: by author surname')).toBeVisible()
    expect(screen.getByText('[Knu97]')).toBeVisible()
    expect(screen.getByText('No matching reference.')).toBeVisible()
  })

  it('labels consistent appearance order by its first occurrence', () => {
    render(<CitationIntegrity report={{ ...clean, ordering: { convention: 'appearance', consistent: true } }} />)

    expect(screen.getByText('Order: by first appearance')).toBeVisible()
  })

  it('keeps the warning when numbering differs from appearance order', () => {
    render(<CitationIntegrity report={{ ...clean, ordering: { convention: 'appearance', consistent: false } }} />)

    expect(screen.getByText('Numbering differs from order of appearance')).toBeVisible()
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
      if (node.style?.background) return node.style.background
    }
    return 'var(--color-bg-primary)'
  }

  it.each(Object.keys(reports))('keeps %s readable in both themes', name => {
    render(<CitationIntegrity report={reports[name]} />)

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
