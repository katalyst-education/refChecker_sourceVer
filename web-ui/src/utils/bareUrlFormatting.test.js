import { describe, expect, it } from 'vitest'
import { exportReferenceAsBibtex, exportReferenceAsRIS, exportReferenceAsStyle } from './formatters'

const url = 'https://example.org/notes'
// The API returns a cited bare URL as its own title, without an author.
const bare = { title: url, authors: [], year: null, venue: '', cited_url: url, errors: [], warnings: [] }
const count = text => text.split(url).length - 1

describe('a cited bare URL', () => {
  it.each(['plaintext', 'apa', 'mla', 'chicago', 'ieee', 'vancouver', 'bibitem'])('is printed once in %s', style => {
    expect(count(exportReferenceAsStyle(bare, style))).toBe(1)
  })

  it.each(['plaintext', 'apa', 'ieee'])('follows a real title in %s', style => {
    const text = exportReferenceAsStyle({ ...bare, title: 'Release notes', authors: ['Example Project Team'] }, style)
    expect(text).toContain('Example Project Team')
    expect(text).toContain('Release notes')
    expect(count(text)).toBe(1)
  })

  it('keeps the link field of structured formats', () => {
    expect(exportReferenceAsBibtex(bare)).toContain('url = {' + url)
    expect(exportReferenceAsRIS(bare)).toContain('UR  - ' + url)
  })
})
