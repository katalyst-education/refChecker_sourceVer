import { describe, expect, it } from 'vitest'
import { downloadName, reportDownloadName } from './reportDownload'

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

describe('reportDownloadName', () => {
  it('never reproduces the uploaded manuscript name (QA B26)', () => {
    expect(reportDownloadName('sv-fixture-paper.docx', 'docx')).toBe('sv-fixture-paper-SourceVerifier-report.docx')
    expect(reportDownloadName('sv-fixture-paper.docx', 'html')).toBe('sv-fixture-paper-SourceVerifier-report.html')
    expect(reportDownloadName('sv-fixture-paper.docx', 'md')).toBe('sv-fixture-paper-SourceVerifier-report.md')
    expect(reportDownloadName('Paper.PDF', 'pdf')).toBe('Paper-SourceVerifier-report.pdf')
    expect(reportDownloadName('refs.bib', 'docx')).toBe('refs-SourceVerifier-report.docx')
  })

  it('keeps dotted titles that are not upload names', () => {
    expect(reportDownloadName('Node.js in practice', 'docx')).toBe('Node.js-in-practice-SourceVerifier-report.docx')
    expect(reportDownloadName('My Paper', 'html')).toBe('My-Paper-SourceVerifier-report.html')
  })

  it('names untitled reports plainly', () => {
    expect(reportDownloadName('', 'docx')).toBe('SourceVerifier-report.docx')
    expect(reportDownloadName('.docx', 'md')).toBe('SourceVerifier-report.md')
    expect(reportDownloadName(undefined, 'html')).toBe('SourceVerifier-report.html')
  })
})
