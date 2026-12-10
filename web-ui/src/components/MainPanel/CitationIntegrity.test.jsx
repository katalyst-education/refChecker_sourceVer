import { render, screen, within } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import CitationIntegrity from './CitationIntegrity'

const getCitationIntegrity = vi.hoisted(() => vi.fn())
vi.mock('../../utils/api', () => ({ getCitationIntegrity }))

const clean = {
  has_text: true,
  abstained: false,
  scheme: 'bracket',
  issues: [],
  badge: { label: 'consistent' },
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
    expect(screen.getByText('Order: alphabetical')).toBeVisible()
    expect(screen.getByText('[Knu97]')).toBeVisible()
    expect(screen.getByText('No matching reference.')).toBeVisible()
  })

  it('explains why the numbering could not be checked', () => {
    render(<CitationIntegrity checkId={12} report={{
      ...clean, has_text: false, abstained: true, badge: { label: 'n/a' },
    }} />)

    expect(screen.getByText('The paper body is unavailable.')).toBeVisible()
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
