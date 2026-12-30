import { describe, expect, it } from 'vitest'
import {
  exportReferenceAsBibtex,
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
    // The extraction keeps a specific parsed type; it reads as its general kind.
    [{ type: 'phdthesis', institution: 'Example University' }, 'Ph.D. thesis, Example University'],
    [{ type: 'MastersThesis', institution: 'Example University' }, "Master's thesis, Example University"],
    [{ type: 'mastersthesis', thesis_type: 'diploma' }, 'Diploma thesis'],
    [{ type: 'dissertation', institution: 'Example University' }, 'Thesis, Example University'],
    [{ type: 'techreport', institution: 'Example Lab', report_number: 'TR-42' }, 'Example Lab, Tech. Rep. TR-42'],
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

  it.each([
    [{ cited_metadata: { type: 'thesis' } }, 'Thesis', 'mastersthesis', 'THES'],
    [{ cited_metadata: { type: 'thesis', thesis_type: null, institution: null } }, 'Thesis', 'mastersthesis', 'THES'],
    [{ cited_metadata: {}, original_reference: thesis }, null, 'article', 'JOUR'],
    [{ cited_metadata: { type: null }, original_reference: thesis }, null, 'article', 'JOUR'],
    [{ original_reference: { type: 'mastersthesis' } }, "Master's thesis", 'mastersthesis', 'THES'],
    [{ cited_metadata: null, original_reference: { type: 'mastersthesis' } }, "Master's thesis", 'mastersthesis', 'THES'],
    [{ cited_metadata: [], original_reference: { type: 'mastersthesis' } }, "Master's thesis", 'mastersthesis', 'THES'],
    [{ original_reference: {}, cited_metadata: null }, null, 'article', 'JOUR'],
    [{}, 'Ph.D. thesis, Example University', 'phdthesis', 'THES'],
    [{ cited_metadata: { type: 'thesis', bibtex_type: 'mastersthesis' } }, 'Thesis', 'mastersthesis', 'THES'],
  ])('does not mix the type fields from %j with the row for exports', (snapshots, detail, bibtexType, risType) => {
    const ref = { ...thesis, bibtex_type: 'phdthesis', ...snapshots }
    const text = exportReferenceAsPlainText(ref)
    if (detail) expect(text).toContain(`A Synthetic Study. ${detail}.`)
    else expect(text).not.toMatch(/thesis/i)
    if (detail !== 'Ph.D. thesis, Example University') expect(text).not.toContain('Example University')
    expect(exportReferenceAsBibtex(ref)).toMatch(`@${bibtexType}{`)
    expect(exportReferenceAsRIS(ref)).toMatch(`TY  - ${risType}`)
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

  it('exports a specific parsed type like its general kind', () => {
    const phd = { ...base, type: 'phdthesis', institution: 'Example University' }
    expect(exportReferenceAsPlainText(phd)).toContain('A Synthetic Study. Ph.D. thesis, Example University.')
    expect(exportReferenceAsBibtex(phd)).toMatch(/^@phdthesis\{/)
    expect(exportReferenceAsBibtex(phd)).toContain('school = {Example University}')
    const thes = exportReferenceAsRIS(phd)
    expect(thes).toContain('TY  - THES')
    expect(thes).toContain('M3  - Ph.D. thesis')
    const master = { ...base, cited_metadata: { ...base, type: 'mastersthesis', institution: 'Example University' } }
    expect(exportReferenceAsBibtex(master)).toMatch(/^@mastersthesis\{/)
    expect(exportReferenceAsRIS(master)).toContain("M3  - Master's thesis")
    const tech = { ...base, type: 'techreport', institution: 'Example Lab', report_number: 'TR-42', issue: 'TR-42' }
    expect(exportReferenceAsBibtex(tech)).toMatch(/^@techreport\{/)
    expect(exportReferenceAsBibtex(tech).match(/number = \{TR-42\}/g)).toHaveLength(1)
    const rprt = exportReferenceAsRIS(tech)
    expect(rprt).toContain('TY  - RPRT')
    expect(rprt).toContain('M1  - TR-42')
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

// Same rows as tests/unit/test_document_kind_exports.py, so both BibTeX
// exporters are checked against one expectation.
const backendRow = { errors: [], warnings: [] }
const THESIS = { ...backendRow, title: 'Quiet flows in lunar dust', authors: ['A. Bexter'], year: 2003, venue: '',
  type: 'thesis', thesis_type: 'phd', institution: 'Univ. of Nordstadt' }
const MASTER = { ...THESIS, title: 'Stille Strömungen im Mondstaub', year: 2019, thesis_type: 'master',
  institution: 'Hochschule Südfeld' }
const DIPLOMA = { ...MASTER, thesis_type: 'diploma' }
const REPORT = { ...backendRow, title: 'Tables of zorp constants', authors: ['C. Dorn'], year: 1970, venue: '',
  type: 'report', institution: 'National Office of Zorps (U.S.)', report_number: '31' }
const PATENT = { ...backendRow, title: 'A spinning gadget', authors: ['E. Fanz'], year: 1993, venue: '',
  type: 'patent', patent_number: 'US 5,232,871' }

describe('BibTeX document kinds like backend/export.py', () => {
  it.each([
    [THESIS, '@phdthesis', ['school = {Univ. of Nordstadt}']],
    [MASTER, '@mastersthesis', ['school = {Hochschule Südfeld}']],
    [DIPLOMA, '@mastersthesis', ['school = {Hochschule Südfeld}', 'type = {Diploma thesis}']],
    [REPORT, '@techreport', ['institution = {National Office of Zorps (U.S.)}', 'number = {31}']],
    [PATENT, '@misc', ['note = {Patent US 5,232,871}']],
  ])('exports %#', (row, entry, fields) => {
    const text = exportReferenceAsBibtex(row)
    expect(text.startsWith(entry + '{')).toBe(true)
    for (const field of fields) expect(text).toContain(field)
  })

  it.each(['31', '4'])('exports a report number once in BibTeX and keeps issue %s in text', issue => {
    const row = { ...REPORT, issue }
    const text = exportReferenceAsBibtex(row)
    expect(text.match(/number = /g)).toHaveLength(1)
    expect(text).toContain('number = {31}')
    expect(exportReferenceAsPlainText(row)).toContain(`Tech. Rep. 31. no. ${issue}`)
    expect(exportReferenceAsStyle(row, 'ieee')).toContain(`Tech. Rep. 31, no. ${issue}`)
    expect(exportReferenceAsPlainText(REPORT)).not.toContain('no. 31')
  })

  it('keeps other rows unchanged', () => {
    const row = { ...REPORT, type: 'other', venue: 'Zorp Letters' }
    const text = exportReferenceAsBibtex(row)
    expect(text.startsWith('@article{')).toBe(true)
    expect(text).not.toContain('number = {31}')
  })
})

describe('RIS arXiv accession number', () => {
  it('writes the cited arXiv identifier', () => {
    const preprint = { ...base, venue: 'arXiv', arxiv_id: '2501.01234' }
    const ris = exportReferenceAsRIS(preprint)
    expect(ris).toContain('AN  - arXiv:2501.01234')
    expect(ris).toContain('TY  - GEN')
  })

  it('types a row by its arXiv identifier alone', () => {
    expect(exportReferenceAsRIS({ ...base, venue: '', arxiv_id: '2501.01234' })).toContain('TY  - GEN')
  })
})

describe('RIS type of a confirmed journal article', () => {
  it.each([
    [{ cited_metadata: { publication_type: 'journal-article' } }, 'JOUR'],
    [{ cited_metadata: { publication_type: 'preprint' }, publication_type: 'journal-article' }, 'GEN'],
    [{ cited_metadata: {}, publication_type: 'journal-article' }, 'GEN'],
    [{ cited_metadata: null, original_reference: { publication_type: 'journal-article' } }, 'JOUR'],
    [{ publication_type: 'journal-article' }, 'JOUR'],
  ])('selects one RIS publication type from %j', (snapshots, type) => {
    const row = { ...base, venue: 'Zorp Letters', arxiv_id: '2501.01234', ...snapshots }
    expect(exportReferenceAsRIS(row)).toContain(`TY  - ${type}`)
  })

  it('keeps a confirmed journal article a journal record despite an arXiv identifier', () => {
    const row = { ...base, type: 'journal-article', venue: 'Zorp Letters', doi: '10.5555/zorp.1', arxiv_id: '2501.01234' }
    const ris = exportReferenceAsRIS(row)
    expect(ris).toContain('TY  - JOUR')
    expect(ris).toContain('JO  - Zorp Letters')
    expect(ris).not.toContain('T2  - ')
    expect(ris).toContain('AN  - arXiv:2501.01234')
  })

})

describe('typed BibTeX entry fields', () => {
  it('uses a printed phdthesis BibTeX type like backend/export.py', () => {
    const row = { ...thesis, thesis_type: undefined, bibtex_type: 'phdthesis' }
    expect(exportReferenceAsBibtex(row).startsWith('@phdthesis{')).toBe(true)
  })

  it('writes one number field for a report with its own issue', () => {
    const text = exportReferenceAsBibtex({ ...report, issue: '4' })
    expect(text.match(/number = /g)).toHaveLength(1)
    expect(text).toContain('number = {TR-42}')
    expect(text).toContain('issue = {4}')
  })

  it('does not export an issue as a report number when the report has no number', () => {
    const text = exportReferenceAsBibtex({ ...report, report_number: null, issue: '31' })
    expect(text).not.toContain('number = ')
    expect(text).toContain('issue = {31}')
  })
})
