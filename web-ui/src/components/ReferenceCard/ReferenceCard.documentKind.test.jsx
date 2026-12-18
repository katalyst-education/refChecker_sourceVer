import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../../utils/api', () => ({ getVenueProfile: vi.fn(), fetchAuthorProfile: vi.fn() }))
vi.mock('../../utils/tauriBridge', () => ({ openExternal: vi.fn(), isTauri: () => false }))

import ReferenceCard from './ReferenceCard'

const base = {
  status: 'verified', title: 'A Synthetic Study', authors: ['Jane Doe'], year: 2020, venue: '',
  errors: [], warnings: [], suggestions: [],
}

describe('ReferenceCard document kind line', () => {
  it.each([
    [{ type: 'thesis', thesis_type: 'phd', institution: 'Example University' }, 'Ph.D. thesis, Example University'],
    [{ type: 'report', institution: 'Example Lab', report_number: 'TR-42' }, 'Example Lab, Tech. Rep. TR-42'],
    [{ type: 'patent', patent_number: 'US 1234567 B2' }, 'Patent US 1234567 B2'],
    [{ type: 'phdthesis', institution: 'Example University' }, 'Ph.D. thesis, Example University'],
    [{ type: 'techreport', institution: 'Example Lab', report_number: 'TR-42' }, 'Example Lab, Tech. Rep. TR-42'],
  ])('shows the detail when the venue is empty', (fields, detail) => {
    render(<ReferenceCard reference={{ ...base, ...fields }} index={0} />)
    expect(screen.getByText(detail)).toBeInTheDocument()
  })

  it('keeps a cited venue as the only venue line', () => {
    render(<ReferenceCard reference={{ ...base, venue: 'Journal of Examples', type: 'thesis', institution: 'Example University' }} index={0} />)
    expect(screen.getByText('Journal of Examples')).toBeInTheDocument()
    expect(screen.queryByText('Thesis, Example University')).not.toBeInTheDocument()
  })

  it('shows nothing for untyped rows', () => {
    render(<ReferenceCard reference={{ ...base, institution: 'Example University' }} index={0} />)
    expect(screen.queryByText(/Example University/)).not.toBeInTheDocument()
  })

  it.each([
    [{ cited_metadata: { type: 'thesis' } }, 'Thesis'],
    [{ cited_metadata: { type: 'thesis', thesis_type: null, institution: null } }, 'Thesis'],
    [{ cited_metadata: {}, original_reference: { type: 'phdthesis' } }, null],
    [{ cited_metadata: { type: null }, original_reference: { type: 'phdthesis' } }, null],
    [{ original_reference: { type: 'mastersthesis' } }, "Master's thesis"],
    [{ cited_metadata: null, original_reference: { type: 'mastersthesis' } }, "Master's thesis"],
    [{ cited_metadata: [], original_reference: { type: 'mastersthesis' } }, "Master's thesis"],
    [{ original_reference: {}, cited_metadata: null }, null],
    [{}, 'Ph.D. thesis, Outer University'],
  ])('selects one cited snapshot from %j', (snapshots, detail) => {
    const reference = { ...base, type: 'phdthesis', institution: 'Outer University', thesis_type: 'phd', ...snapshots }
    render(<ReferenceCard reference={reference} index={0} />)

    if (detail) expect(screen.getByText(detail)).toBeInTheDocument()
    if (!detail) expect(screen.queryByText(/thesis/i)).not.toBeInTheDocument()
    if (detail !== 'Ph.D. thesis, Outer University') expect(screen.queryByText(/Outer University/)).not.toBeInTheDocument()
  })

  it('reads the detail from the cited snapshot the API delivers', () => {
    // project_verification_result keeps the type fields in cited_metadata only.
    const cited = { type: 'thesis', thesis_type: 'phd', institution: 'Example University' }
    const { rerender } = render(<ReferenceCard reference={{ ...base, cited_metadata: cited }} index={0} />)
    expect(screen.getByText('Ph.D. thesis, Example University')).toBeInTheDocument()
    rerender(<ReferenceCard reference={{ ...base, cited_metadata: { ...cited, thesis_type: 'master' } }} index={0} />)
    expect(screen.getByText("Master's thesis, Example University")).toBeInTheDocument()
  })
})
