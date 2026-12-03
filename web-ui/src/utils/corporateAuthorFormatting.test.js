import { describe, expect, it } from 'vitest'
import { exportReferenceAsStyle, exportReferenceAsRIS, getCorrectionCandidate, normalizeAuthors } from './formatters'

const corporate = 'IBULU and IEA-PVPS'
const report = { title: 'End-of-life management: Segoh psomobojrook panels', authors: [corporate],
  year: 2016, errors: [], warnings: [] }
const styles = ['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibitem', 'bibtex']

describe('corporate authors retain their source names', () => {
  it.each(styles)('preserves the joined institutional byline in %s', style => {
    const citation = exportReferenceAsStyle(report, style)
    expect(citation).toContain(corporate)
    expect(citation).not.toContain('I. A. IEA-PVPS')
    expect(citation).not.toContain('IEA-PVPS, I.')
    if (style === 'bibtex') expect(citation).toContain('author = {{IBULU and IEA-PVPS}},')
  })

  it.each(styles)('preserves explicit organization names beside personal authors in %s', style => {
    const citation = exportReferenceAsStyle({ ...report, authors: [
      { name: 'Acme Blue', kind: 'organization' }, { given: 'Sjipjifii', family: 'Wufpacl' },
    ] }, style)
    expect(citation).toContain('Acme Blue')
    expect(citation).not.toContain('A. Blue')
    expect(citation).toContain('Wufpacl')
  })

  it.each(styles)('preserves the supported institutional byline against personal-author replacements in %s', style => {
    const source = { ...report, author_list_diff: { status: 'confirmed', reason: 'institutional_authorship',
      cited_authors: [corporate], actual_authors: ['Sjipjifii Wufpacl', 'Ajhfaet Wiwa', 'G. Hiatz'] },
    corrected_reference: { authors: ['Sjipjifii Wufpacl', 'Ajhfaet Wiwa', 'G. Hiatz'], title: 'Confirmed report title' } }
    expect(getCorrectionCandidate(source)).toEqual({ title: 'Confirmed report title' })
    const citation = exportReferenceAsStyle(source, style)
    expect(citation).toContain(corporate)
    expect(citation).toContain('Confirmed report title')
    expect(citation).not.toContain('Wufpacl')
  })

  it('preserves conjunctions and commas inside organizational string and literal inputs', () => {
    expect(normalizeAuthors(corporate)).toEqual([corporate])
    expect(normalizeAuthors('National Institute for Health and Care Excellence'))
      .toEqual(['National Institute for Health and Care Excellence'])
    expect(normalizeAuthors([{ literal: corporate }])).toEqual([corporate])
    expect(normalizeAuthors([{ literal: 'Department of Evetfz, Office of Science' }]))
      .toEqual(['Department of Evetfz, Office of Science'])
    expect(exportReferenceAsRIS(report)).toContain(`AU  - ${corporate}`)
  })

  it('keeps established individual initial formatting', () => {
    const person = { ...report, authors: ['Sjipjifii Wufpacl', 'Ajhfaet Wiwa', 'G. Hiatz'] }
    expect(exportReferenceAsStyle(person, 'ieee')).toContain('S. Wufpacl, A. Wiwa, G. Hiatz')
    expect(exportReferenceAsStyle(person, 'apa')).toContain('Wufpacl, S.')
    expect(exportReferenceAsStyle(person, 'vancouver')).toContain('Wufpacl S, Wiwa A, Hiatz G')
  })
})
