import { afterEach, describe, expect, it } from 'vitest'
import {
  exportCorrectedListAsStyle, exportDiffAsMarkdown, exportReferenceAsBibtex, exportReferenceAsMarkdown,
  exportReferenceAsPlainText, exportReferenceAsRIS, exportReferenceAsStyle,
} from './formatters'
import { hasActionableCorrection } from './correctionUtils'

const work = { title: 'Synthetic widgets', year: 2015, venue: 'Widget Letters' }
const three = { ...work, authors: ['Example, A.', 'Sample, B.', 'Tester, C.'] }
const shortened = { ...work, authors: ['Page, M. J.', 'et al'] }
const textStyles = ['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibitem']

const customStyle = template => localStorage.getItem.mockReturnValue(JSON.stringify([{ id: 'own', label: 'Own', template }]))

afterEach(() => localStorage.getItem.mockReset())

describe('the author list of a citation ends with one period', () => {
  it.each([
    [['Example, A.', 'Sample, B.', 'Tester, C.'], 'Example, A., Sample, B., Tester, C. 2015. Synthetic widgets. Widget Letters.'],
    [['Example, A.'], 'Example, A. 2015. Synthetic widgets. Widget Letters.'],
    [['Bo Sample Jr.'], 'Bo Sample Jr. 2015. Synthetic widgets. Widget Letters.'],
    [['Acme Widgets Inc.'], 'Acme Widgets Inc. 2015. Synthetic widgets. Widget Letters.'],
    [['Ada Example'], 'Ada Example. 2015. Synthetic widgets. Widget Letters.'],
    [[], '2015. Synthetic widgets. Widget Letters.'],
  ])('in plain text for %j', (authors, expected) => {
    expect(exportReferenceAsPlainText({ ...work, authors })).toBe(expected)
  })

  it('keeps the period when nothing follows the authors', () => {
    expect(exportReferenceAsPlainText({ authors: ['Example, A.'] })).toBe('Example, A.')
  })

  it.each(textStyles)('in %s, with a full, a shortened and a capped list', style => {
    const four = { ...work, authors: [...three.authors, 'Muster, D.'] }
    for (const ref of [three, four, shortened, { ...work, authors: ['Acme Widgets Inc.'] }]) {
      expect(exportReferenceAsStyle(ref, style)).not.toContain('..')
      expect(exportReferenceAsStyle(ref, style, 0, { max_authors: 2, et_al_threshold: 3 })).not.toContain('..')
    }
  })

  it('in a custom style that prints the period itself', () => {
    customStyle('{authors}. {title}. {unknown}.')
    expect(exportReferenceAsStyle(three, 'custom:own')).toBe('Example, A., Sample, B., Tester, C. Synthetic widgets. {unknown}.')
    expect(exportReferenceAsStyle({ ...work, authors: ['Ada Example'] }, 'custom:own')).toBe('Ada Example. Synthetic widgets. {unknown}.')
  })
})

describe('a shortened author list stays shortened', () => {
  it.each([
    ['plaintext', 'Page, M. J. et al. 2015. '],
    ['apa', 'Page, M. J., et al. (2015). '],
    ['mla', 'Page, M. J., et al. "Synthetic'],
    ['chicago', 'Page, M. J., et al. 2015. '],
    ['ieee', 'M. J. Page, et al., "Synthetic'],
    ['vancouver', 'Page MJ, et al. Synthetic'],
    ['bibitem', '\\bibitem{ref1} M. J. Page, et al., "Synthetic'],
  ])('in %s', (style, start) => {
    expect(exportReferenceAsStyle(shortened, style).startsWith(start)).toBe(true)
  })

  it.each([
    ['apa', 'Example, A., Sample, B., et al. (2015).'],
    ['mla', 'Example, A., et al. "Synthetic'],
    ['chicago', 'Example, A., Sample, B., et al. 2015.'],
  ])('in %s without joining two names as if they were all', (style, start) => {
    const ref = { ...work, authors: ['Example, A.', 'Sample, B.', 'et al.'] }
    expect(exportReferenceAsStyle(ref, style).startsWith(start)).toBe(true)
  })

  it('in Markdown and custom styles', () => {
    expect(exportReferenceAsMarkdown(shortened)).toContain('**Authors:** Page, M. J. et al.')
    customStyle('{authors} ({year})')
    expect(exportReferenceAsStyle(shortened, 'custom:own')).toBe('Page, M. J., et al. (2015)')
    expect(exportReferenceAsStyle({ ...work, authors: ['et al.'] }, 'custom:own')).toBe(' (2015)')
  })

  it('beside a correction of one name or of another field', () => {
    const issue = { error_type: 'author', error_details: 'Author 1 mismatch', actual_value: 'Page, N. J.' }
    expect(exportReferenceAsPlainText({ ...shortened, warnings: [issue] })).toBe('Page, N. J. et al. 2015. Synthetic widgets. Widget Letters.')
    const fixed = { ...shortened, corrected_reference: { year: 2016 } }
    expect(exportCorrectedListAsStyle([fixed], 'plaintext')).toBe('Page, M. J. et al. 2016. Synthetic widgets. Widget Letters.')
    expect(exportDiffAsMarkdown({ references: [fixed], style: 'plaintext' }).match(/Page, M\. J\. et al\. /g)).toHaveLength(2)
  })

  it('unless a correction supplies the whole list', () => {
    const ref = { ...shortened, corrected_reference: { authors: ['Page, M. J.', 'Sample, B.'] } }
    expect(exportReferenceAsPlainText(ref)).toBe('Page, M. J. and Sample, B. 2015. Synthetic widgets. Widget Letters.')
  })

  it('without suggesting a correction or adding a person to a reference manager', () => {
    for (const style of [...textStyles, 'bibtex']) expect(hasActionableCorrection(shortened, style)).toBe(false)
    expect(exportReferenceAsBibtex(shortened)).toContain('author = {Page, M. J.}')
    expect(exportReferenceAsRIS(shortened).match(/^AU {2}- /gm)).toHaveLength(1)
  })
})
