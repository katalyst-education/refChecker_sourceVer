import { SINGLE_UPLOAD_EXTENSIONS } from './uploadFiles'

export function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = filename
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

export const safeName = (t) => (t || 'sourceverifier-report').replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 80).replace(/^-+|-+$/g, '') || 'sourceverifier-report'

// A title taken from an upload ("paper.docx") must not become "paper.docx.docx":
// drop a trailing extension identical to the export's before appending it.
export const downloadName = (title, ext) => {
  const suffix = `.${ext}`
  const t = title || ''
  const stem = t.toLowerCase().endsWith(suffix.toLowerCase()) ? t.slice(0, -suffix.length) : t
  return `${safeName(stem)}${suffix}`
}

// B26: a report must never carry the uploaded manuscript's name ("paper.docx"
// exported as Word was "paper.docx" again). Drop the upload's extension and mark
// every format as a report; mirrors _report_filename in backend/main.py.
export const reportDownloadName = (title, ext) => {
  const t = title || ''
  const upload = SINGLE_UPLOAD_EXTENSIONS.find((suffix) => t.toLowerCase().endsWith(suffix))
  // Same ASCII rule as the server's Content-Disposition stem (no leading/trailing "." or "-").
  const stem = (upload ? t.slice(0, -upload.length) : t)
    .replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 80).replace(/^[.-]+|[.-]+$/g, '')
  return stem ? `${stem}-SourceVerifier-report.${ext}` : `SourceVerifier-report.${ext}`
}

export const FORMATS = [
  { id: 'html', label: 'HTML', ext: 'html', hint: 'Self-contained webpage' },
  { id: 'pdf', label: 'PDF', ext: 'pdf', hint: 'Print-ready document' },
  { id: 'md', label: 'Markdown', ext: 'md', hint: 'LLM-ingestible text' },
  { id: 'docx', label: 'Word', ext: 'docx', hint: 'Editable .docx' },
]
