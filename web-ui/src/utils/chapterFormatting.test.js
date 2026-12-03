import { describe, expect, it } from 'vitest'
import { exportReferenceAsRIS, exportReferenceAsStyle, getCorrectionCandidate } from './formatters'
import { previewCorrection, revertCorrectionPreview, snapshotCorrectionFields } from './correctionFields'

function chapter() {
  const source = {
    title: 'Secondary ion mejk snimltanucrz', authors: ['A. V. Wargik'], year: 2017,
    pages: '44–49', type: 'book-chapter', doi: '10.1234/chapter',
    chapter: { title: 'Secondary ion mejk snimltanucrz', authors: ['A. V. Wargik'], pages: '44–49', year: 2017 },
    host_book: { title: 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz', edition: '2nd ed.',
      publisher: 'Academic Press', editors: ['John Host Editor'], year: 2017, isbn: '9780128032244' },
  }
  return { ...source, cited_metadata: structuredClone(source),
    corrected_reference: { pages: '44–50', host_book: { edition: '3rd ed.', year: 2018 } } }
}

describe('chapter and containing-book correction presentation', () => {
  it.each(['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibtex', 'bibitem'])(
    'preserves the chapter identity while applying host metadata in %s', style => {
      const output = exportReferenceAsStyle(chapter(), style)
      for (const value of ['Wargik', 'Secondary ion mejk snimltanucrz', 'Ejlfdmecokee of Spongfodkolj and Snimltanucrz',
        '3rd ed.', '44–50', '2017', '2018', 'John Host Editor']) expect(output).toContain(value)
      expect(output).not.toContain('2nd ed.')
      if (style === 'bibtex') {
        expect(output).toMatch(/^@incollection/)
        expect(output).toContain('author = {A. V. Wargik}')
        expect(output).toContain('editor = {John Host Editor}')
        expect(output).toContain('doi = {10.1234/chapter}')
      }
    },
  )

  it('retains unsupported host editions while allowing an independently supported host year', () => {
    const ref = chapter()
    ref.warnings = [{ error_type: 'host_book_edition', component: 'host_book', correction_supported: false,
      actual_value: '4th ed.', ref_host_book_correct: { edition: '4th ed.' } }]
    expect(getCorrectionCandidate(ref)).toEqual({ pages: '44–50', host_book: { year: 2018 } })
    const text = exportReferenceAsStyle(ref, 'bibtex')
    expect(text).toContain('edition = {2nd ed.}')
    expect(text).not.toContain('4th ed.')
    expect(text).toContain('title = {Secondary ion mejk snimltanucrz}')
  })

  it('keeps cited chapter pages when their evidence remains unresolved', () => {
    const ref = chapter()
    ref.warnings = [{ error_type: 'chapter_pages_unverified', component: 'chapter', field: 'pages',
      correction_supported: false, metadata_classification: 'publication_field_unverified' }]
    expect(getCorrectionCandidate(ref)).toEqual({ host_book: { edition: '3rd ed.', year: 2018 } })
    const text = exportReferenceAsStyle(ref, 'bibtex')
    expect(text).toContain('pages = {44–49}')
    expect(text).toContain('edition = {3rd ed.}')
  })

  it('reads supported typed host findings without interpreting them as chapter fields', () => {
    const ref = chapter()
    ref.corrected_reference = null
    ref.warnings = [{ error_type: 'host_book_title', component: 'host_book', correction_supported: true,
      actual_value: 'The Correct Ejlfdmecokee', ref_host_book_correct: { title: 'The Correct Ejlfdmecokee' } }]
    const output = exportReferenceAsStyle(ref, 'bibtex')
    expect(output).toContain('title = {Secondary ion mejk snimltanucrz}')
    expect(output).toContain('booktitle = {The Correct Ejlfdmecokee}')
  })

  it('exports chapter and host roles to RIS with their own fields', () => {
    const text = exportReferenceAsRIS(chapter())
    expect(text).toContain('TY  - CHAP')
    expect(text).toContain('AU  - A. V. Wargik')
    expect(text).toContain('A2  - John Host Editor')
    expect(text).toContain('PY  - 2017')
    expect(text).toContain('ET  - 3rd ed.')
    expect(text).toContain('SP  - 44')
    expect(text).toContain('EP  - 50')
  })

  it('transports and restores nested source objects after a partial host fix', () => {
    const source = chapter()
    const preview = previewCorrection(source, source.corrected_reference)
    expect(preview.host_book).toMatchObject({ title: source.host_book.title, edition: '3rd ed.', year: 2018 })
    expect(preview.chapter.pages).toBe('44–50')
    expect(source.chapter.pages).toBe('44–49')
    expect(revertCorrectionPreview(preview)).toEqual(source)
    const snapshot = snapshotCorrectionFields(source, true)
    expect(snapshot.host_book).toEqual(source.host_book)
    expect(snapshot.chapter).toEqual(source.chapter)
    snapshot.host_book.edition = 'Changed'
    expect(source.host_book.edition).toBe('2nd ed.')
  })
})
