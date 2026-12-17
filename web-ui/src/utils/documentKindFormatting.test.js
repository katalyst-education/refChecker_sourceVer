import { describe, expect, it } from 'vitest'
import {
  exportReferenceAsMarkdown,
  exportReferenceAsPlainText,
  exportReferenceAsRIS,
  exportReferenceAsStyle,
  formatDocumentKindDetail,
} from './formatters'

// Synthetic rows: the backend types theses, reports and patents and clears
// the venue that only repeated the document type.
const base = { title: 'A Synthetic Study', authors: ['Jane Doe'], year: 2020, venue: '', errors: [], warnings: [] }
const thesis = { ...base, type: 'thesis', thesis_type: 'phd', institution: 'Example University' }
const report = { ...base, type: 'report', institution: 'Example Lab', report_number: 'TR-42' }
const patent = { ...base, type: 'patent', patent_number: 'US 1234567 B2' }

describe('formatDocumentKindDetail', () => {
  it.each([
    [{ type: 'thesis', thesis_type: 'phd', institution: 'Example University' }, 'Ph.D. thesis, Example University'],
    [{ type: 'thesis', thesis_type: 'master', institution: 'Example University' }, "Master's thesis, Example University"],
    [{ type: 'thesis', thesis_type: 'diploma' }, 'Diploma thesis'],
    [{ type: 'Thesis', thesis_type: 'bachelor', institution: ' Example University ' }, "Bachelor's thesis, Example University"],
    [{ type: 'thesis', institution: 'Example University' }, 'Thesis, Example University'],
    [{ type: 'report', institution: 'Example Lab', report_number: 'TR-42' }, 'Example Lab, Tech. Rep. TR-42'],
    [{ type: 'report', institution: 'Example Lab' }, 'Example Lab, Tech. Rep.'],
    [{ type: 'report' }, 'Tech. Rep.'],
    [{ type: 'patent', patent_number: 'US 1234567 B2' }, 'Patent US 1234567 B2'],
    [{ type: 'patent' }, ''],
    [{ type: 'arxiv', institution: 'Example University' }, ''],
    [{ type: 'article', institution: 'Example University', report_number: 'TR-42' }, ''],
    [null, ''],
  ])('renders %j as %j like backend/export.py', (data, expected) => {
    expect(formatDocumentKindDetail(data)).toBe(expected)
  })
})

describe('typed thesis, report and patent exports', () => {
  it.each([
    [thesis, 'Ph.D. thesis, Example University'],
    [report, 'Example Lab, Tech. Rep. TR-42'],
    [patent, 'Patent US 1234567 B2'],
  ])('plain text shows the document detail instead of an empty venue', (ref, detail) => {
    expect(exportReferenceAsPlainText(ref)).toContain(`A Synthetic Study. ${detail}.`)
  })

  it('styled text keeps the detail in the publication slot', () => {
    expect(exportReferenceAsStyle(thesis, 'ieee')).toContain('"A Synthetic Study," Ph.D. thesis, Example University, 2020.')
    expect(exportReferenceAsStyle(report, 'apa')).toContain('A Synthetic Study. Example Lab, Tech. Rep. TR-42.')
  })

  it('markdown names the detail on its own line', () => {
    expect(exportReferenceAsMarkdown(patent)).toContain('**Details:** Patent US 1234567 B2')
    expect(exportReferenceAsMarkdown(patent)).not.toContain('**Venue:**')
  })

  it('reads the details from the cited snapshot', () => {
    const ref = { ...base, cited_metadata: { ...thesis } }
    expect(exportReferenceAsPlainText(ref)).toContain('Ph.D. thesis, Example University')
  })

  it('maps typed rows to RIS thesis, report and patent records', () => {
    const thes = exportReferenceAsRIS(thesis)
    expect(thes).toContain('TY  - THES')
    expect(thes).toContain('PB  - Example University')
    expect(thes).toContain('M3  - Ph.D. thesis')
    expect(thes).not.toContain('T2  - ')
    const rprt = exportReferenceAsRIS(report)
    expect(rprt).toContain('TY  - RPRT')
    expect(rprt).toContain('PB  - Example Lab')
    expect(rprt).toContain('M1  - TR-42')
    const pat = exportReferenceAsRIS(patent)
    expect(pat).toContain('TY  - PAT')
    expect(pat).toContain('M1  - US 1234567 B2')
  })

  it('type wins over the venue heuristic', () => {
    expect(exportReferenceAsRIS({ ...report, venue: 'Proceedings of Examples' })).toContain('TY  - RPRT')
  })
})

describe('rows without a document kind export unchanged', () => {
  const article = { ...base, venue: 'Journal of Examples', volume: '3' }

  it('ignores kind fields on other types', () => {
    const extra = { ...article, type: 'article', institution: 'Example University', report_number: 'TR-42', patent_number: 'P-1' }
    for (const exporter of [exportReferenceAsPlainText, exportReferenceAsMarkdown, exportReferenceAsRIS]) {
      expect(exporter(extra)).toBe(exporter(article))
    }
    expect(exportReferenceAsStyle(extra, 'ieee')).toBe(exportReferenceAsStyle(article, 'ieee'))
  })

  it('keeps the arXiv preprint behaviour', () => {
    const preprint = { ...base, type: 'arxiv', venue: 'arXiv', url: 'https://arxiv.org/abs/2501.01234' }
    const ris = exportReferenceAsRIS(preprint)
    expect(ris).toContain('TY  - GEN')
    expect(ris).toContain('T2  - arXiv')
    expect(exportReferenceAsPlainText(preprint)).toBe(exportReferenceAsPlainText({ ...preprint, type: undefined }))
  })

  it('keeps the venue heuristic for untyped theses', () => {
    expect(exportReferenceAsRIS({ ...base, venue: 'PhD dissertation' })).toContain('TY  - THES')
    expect(exportReferenceAsRIS({ ...base, venue: 'Proceedings of Examples' })).toContain('TY  - CPAPER')
  })
})
