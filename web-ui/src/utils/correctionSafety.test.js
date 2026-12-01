import { describe, expect, it } from 'vitest'
import cases from '../../../tests/fixtures/correction_safety_cases.json'
import { exportReferenceAsStyle, exportReferenceAsRIS, getCorrectionCandidate } from './formatters'
import { previewCorrection, revertCorrectionPreview } from './correctionFields'

describe('shared server and browser correction cases', () => {
  for (const testCase of cases) {
    it.each(['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibtex', 'bibitem'])(
      `${testCase.name} in %s`, style => {
        const output = exportReferenceAsStyle(testCase.reference, style)
        for (const expected of testCase.contains) expect(output).toContain(expected)
        for (const denied of testCase.excludes) expect(output).not.toContain(denied)
      },
    )
  }

  it('keeps a supported explicit URL ahead of inferred registry links', () => {
    const ref = { ...cases[4].reference, authoritative_urls: [{ type: 'doi', url: 'https://doi.org/10.1234/old' }] }
    expect(exportReferenceAsStyle(ref, 'bibtex')).toContain('url = {https://example.org/new}')
  })

  it('gives an explicit nested host field precedence over its flat alias', () => {
    const ref = { ...cases[1].reference, corrected_reference: { edition: '4th ed.', host_book: { edition: '3rd ed.' } } }
    const output = exportReferenceAsStyle(ref, 'bibtex')
    expect(output).toContain('edition = {3rd ed.}')
    expect(output).not.toContain('4th ed.')
  })

  it('keeps source-reviewed host metadata blocked in both patch shapes', () => {
    const ref = { ...cases[1].reference, extraction_provenance: { review: { 'host_book.edition': { source: 'Unclear' } } },
      corrected_reference: { edition: '3rd ed.', host_book: { edition: '3rd ed.' } } }
    expect(getCorrectionCandidate(ref)).toEqual({})
    expect(exportReferenceAsStyle(ref, 'bibtex')).toContain('edition = {2nd ed.}')
  })

  it('synchronizes flat host corrections in the preview and restores the source', () => {
    const source = cases[1].reference
    const preview = previewCorrection(source, source.corrected_reference)
    expect(preview.host_book.edition).toBe('3rd ed.')
    expect(source.host_book.edition).toBe('2nd ed.')
    expect(revertCorrectionPreview(preview)).toEqual(source)
  })

  it('retains the corrected book ISBN in reference-manager exports', () => {
    const output = exportReferenceAsRIS(cases[3].reference)
    expect(output).toContain('TY  - BOOK')
    expect(output).toContain('SN  - 9780123744135')
    expect(output).not.toContain('9780128032244')
  })

  it.each([
    ['doi', '10.1234/unsupported', 'doi', 'https://doi.org/10.1234/unsupported'],
    ['arxiv_id', '2301.12345', 'arxiv', 'https://arxiv.org/abs/2301.12345'],
    ['url', 'https://example.org/unsupported', 'other', 'https://example.org/unsupported'],
  ])('enforces denied %s corrections across exports and previews', (field, value, type, url) => {
    const source = { title: 'Study', authors: ['A. Author'], year: 2020 }
    const ref = { ...source, [field]: value, cited_metadata: source,
      authoritative_urls: [{ type, url }], corrected_reference: { [field]: value },
      warnings: [{ error_type: field, correction_supported: false, [`ref_${field}_correct`]: value }] }
    expect(getCorrectionCandidate(ref)).toEqual({})
    for (const style of ['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibtex', 'bibitem']) {
      expect(exportReferenceAsStyle(ref, style)).not.toContain(value)
    }
    expect(exportReferenceAsRIS(ref)).not.toContain(value)
  })

  it('keeps a discovery suggestion separate from a verified publication citation', () => {
    const ref = { title: 'Study', authors: ['A. Author'], year: 2020, doi: '10.1234/printed',
      suggestions: [{ suggestion_details: 'Available copy: https://arxiv.org/abs/2301.12345' }] }
    expect(exportReferenceAsStyle(ref, 'bibtex')).toContain('doi = {10.1234/printed}')
    expect(exportReferenceAsStyle(ref, 'bibtex')).not.toContain('2301.12345')
  })

  it('synchronizes the cited URL in the preview and restores both source aliases', () => {
    const source = { title: 'Study', cited_url: 'https://example.org/old',
      cited_metadata: { title: 'Study', cited_url: 'https://example.org/old' } }
    const preview = previewCorrection(source, { url: 'https://example.org/new' })
    expect(preview.cited_url).toBe('https://example.org/new')
    expect(preview.cited_metadata.cited_url).toBe(preview.url)
    expect(revertCorrectionPreview(preview)).toEqual(source)
  })
})
