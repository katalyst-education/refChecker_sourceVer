import { describe, expect, it } from 'vitest'
import { downloadName } from './reportDownload'

describe('downloadName', () => {
  it('does not double the extension of an upload title (QA: .docx.docx)', () => {
    expect(downloadName('ICDTE_DE5031_Bigler_chatti.docx', 'docx')).toBe('ICDTE_DE5031_Bigler_chatti.docx')
    expect(downloadName('Paper.DOCX', 'docx')).toBe('Paper.docx')
    expect(downloadName('paper.pdf', 'pdf')).toBe('paper.pdf')
  })

  it('leaves other formats unchanged', () => {
    expect(downloadName('paper.docx', 'html')).toBe('paper.docx.html')
    expect(downloadName('paper.docx', 'md')).toBe('paper.docx.md')
    expect(downloadName('My Paper', 'docx')).toBe('My-Paper.docx')
  })

  it('falls back for empty titles', () => {
    expect(downloadName('', 'docx')).toBe('sourceverifier-report.docx')
    expect(downloadName('.docx', 'docx')).toBe('sourceverifier-report.docx')
  })
})
