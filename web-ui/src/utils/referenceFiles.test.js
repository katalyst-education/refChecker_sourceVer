import { describe, expect, it } from 'vitest'
import { appendReferenceFiles, draftReferenceFiles, limitsText, readZipEntries, DEFAULT_LIMITS } from './referenceFiles'
import { zipFile } from '../test/zipFile'

const file = (name, size = 10) => new File([new Uint8Array(size)], name)
const sent = draft => {
  const form = new FormData()
  appendReferenceFiles(form, draft)
  return { files: form.getAll('reference_files').map(item => item.name), skip: JSON.parse(form.get('reference_skip')) }
}

describe('reference files before the start', () => {
  it('lists single files and the files of a ZIP, and says what it refuses', async () => {
    const zip = zipFile('sources.zip', { 'sub/': '', 'sub/One.PDF': 'abc', 'two.htm': 'ab', 'data.xlsx': 'x', 'empty.docx': '',
      '../evil.pdf': 'x', '__MACOSX/._One.pdf': 'x', '.DS_Store': 'x' })
    const { added, rejected } = await draftReferenceFiles([file('paper.docx', 7), zip, file('notes.txt')])
    expect(added.map(({ name, type, size, archive }) => [name, type, size, archive])).toEqual([
      ['paper.docx', 'DOCX', 7, null], ['One.PDF', 'PDF', 3, 'sources.zip'], ['two.htm', 'HTML', 2, 'sources.zip'],
    ])
    expect(rejected).toEqual([
      { name: 'data.xlsx', archive: 'sources.zip', reason: 'Only PDF, DOCX and HTML files can be attached.' },
      { name: 'empty.docx', archive: 'sources.zip', reason: 'The file is empty.' },
      { name: 'evil.pdf', archive: 'sources.zip', reason: 'The path points outside the archive.' },
      { name: 'notes.txt', archive: null, reason: 'Only PDF, DOCX and HTML files can be attached.' },
    ])
  })

  it('sends each ZIP once and leaves out what is not in the list', async () => {
    const zip = zipFile('sources.zip', { 'a.pdf': 'a', 'b.txt': 'b', 'c.pdf': 'c', 'd.pdf': 'd' })
    const { added } = await draftReferenceFiles([zip, file('single.pdf')])
    expect(sent(added)).toEqual({ files: ['sources.zip', 'single.pdf'], skip: { 0: [1] } })
    expect(sent(added.filter(item => item.name !== 'c.pdf'))).toEqual({ files: ['sources.zip', 'single.pdf'], skip: { 0: [1, 2] } })
    expect(sent(added.filter(item => !item.archive))).toEqual({ files: ['single.pdf'], skip: null })
    expect(sent([])).toEqual({ files: [], skip: null })
  })

  it('keeps to the limits across several choices', async () => {
    const limits = { files: 3, file_bytes: 100, total_bytes: 150 }
    const first = await draftReferenceFiles([file('a.pdf', 60), file('large.pdf', 101)], [], limits)
    expect(first.rejected.map(item => item.name)).toEqual(['large.pdf'])
    const second = await draftReferenceFiles([file('b.pdf', 60), file('c.pdf', 60), file('d.pdf', 1), file('e.pdf', 1)], first.added, limits)
    expect(second.added.map(item => item.name)).toEqual(['b.pdf', 'd.pdf'])
    expect(second.rejected.map(item => item.reason)).toEqual([expect.stringContaining('in one upload'), 'A check can have at most 3 reference files.'])
    expect(limitsText({ files: 100, file_bytes: 25 * 1024 * 1024 })).toBe('Up to 25 MB per file and 100 files per check.')
    expect(limitsText({ files: 100, file_bytes: null })).toBe('Up to 100 files per check.')
  })

  it('has no limits unless the server sets some', async () => {
    const large = Object.defineProperty(file('large.pdf', 1), 'size', { value: 900 * 1024 * 1024 })
    const { added, rejected } = await draftReferenceFiles([large, ...Array.from({ length: 150 }, (_, index) => file(index + '.pdf', 1))])
    expect([added.length, rejected]).toEqual([151, []])
    expect(limitsText(DEFAULT_LIMITS)).toBe('')
  })

  it.each([['no archive at all', 'The ZIP archive could not be read.'], ['PK\x05\x06' + '\0'.repeat(18), 'The ZIP archive has no files.']])(
    'reports a ZIP without usable files', async (content, reason) => {
      const { added, rejected } = await draftReferenceFiles([new File([content], 'x.zip')])
      expect([added, rejected]).toEqual([[], [{ name: 'x.zip', archive: null, reason }]])
    })

  it('does not trust a ZIP that has more entries than it says', async () => {
    const zip = zipFile('x.zip', { 'a.pdf': 'a', 'secret.pdf': 'b' })
    const bytes = new Uint8Array(await zip.arrayBuffer())
    bytes[bytes.length - 12] = 1
    expect((await draftReferenceFiles([new File([bytes], 'x.zip')])).rejected[0].reason).toBe('The ZIP archive could not be read.')
  })

  it('reads names, a comment and password protection', async () => {
    const zip = zipFile('x.zip', { 'Größe.pdf': 'a', 'b.pdf': 'b' }, { comment: 'a comment', encrypted: ['b.pdf'] })
    expect(await readZipEntries(zip)).toEqual([
      { index: 0, path: 'Größe.pdf', size: 1, encrypted: false }, { index: 1, path: 'b.pdf', size: 1, encrypted: true }])
    expect((await draftReferenceFiles([zip])).rejected[0].reason).toBe('The file is password-protected.')
  })
})
