import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import DetailCard from './DetailCard'
import { buildDetailRows } from '../detailModel'

function renderCard(fields) {
  const [row] = buildDetailRows([{ title: 'Fixture', status: 'unverified', ...fields }])
  render(<DetailCard row={row} format="ieee" actions={{ on: {} }} />)
}

const cited = () => screen.getByText('Cited', { selector: 'dt' }).nextElementSibling

describe('DetailCard cited publication line', () => {
  it('shows report details and year from the cited snapshot, not any other snapshot', () => {
    renderCard({
      venue: 'Uncited journal', year: 2026, type: 'report', report_number: 'TOP-1',
      cited_url: 'https://uncited.example/other',
      cited_metadata: {
        venue: '', year: 2020, type: 'techreport', institution: 'Cited Institute', report_number: 'TR-007',
        url: 'https://cited.example/report',
      },
      original_reference: { venue: 'Older venue' },
      corrected_reference: { institution: 'Matched Institute' },
    })
    expect(cited().textContent).toBe('Cited Institute, Tech. Rep. TR-007 · 2020')
    expect(screen.getByRole('link', { name: 'cited.example/report' })).toHaveAttribute('href', 'https://cited.example/report')
    expect(screen.queryByRole('link', { name: 'uncited.example/other' })).not.toBeInTheDocument()
  })

  it('uses the legacy original snapshot as a whole even without a year', () => {
    renderCard({
      year: 2026,
      original_reference: { type: 'phdthesis', institution: 'Fixture University' },
    })
    expect(cited().textContent).toBe('Ph.D. thesis, Fixture University')
  })

  it('uses flat cited fields for a legacy row without snapshots', () => {
    renderCard({ year: 1998, type: 'patent', patent_number: 'ZZ 123' })
    expect(cited().textContent).toBe('Patent ZZ 123 · 1998')
  })

  it('displays the BibTeX kind even when the report routes to arXiv', () => {
    renderCard({
      cited_metadata: { type: 'arxiv', bibtex_type: 'techreport', report_number: 'TR-007', institution: 'Cited Institute' },
    })
    expect(cited().textContent).toBe('Cited Institute, Tech. Rep. TR-007')
  })

  it('keeps an explicit venue instead of showing the document kind', () => {
    renderCard({ venue: 'Legacy venue', year: 2019, type: 'report', report_number: 'TR-7' })
    expect(cited().textContent).toBe('Legacy venue · 2019')
  })

  it('does not fill an empty cited snapshot from the original or the flat fields', () => {
    renderCard({
      venue: 'Uncited journal', year: 2026, type: 'report', report_number: 'TOP-1',
      cited_metadata: {}, original_reference: { venue: 'Older venue', year: 2015 },
    })
    expect(screen.queryByText('Cited', { selector: 'dt' })).not.toBeInTheDocument()
  })
})
