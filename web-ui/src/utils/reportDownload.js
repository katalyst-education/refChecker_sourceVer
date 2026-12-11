export function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url; a.download = filename
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 4000)
}

export const safeName = (t) => (t || 'sourceverifier-report').replace(/[^A-Za-z0-9._-]+/g, '-').slice(0, 80).replace(/^-+|-+$/g, '') || 'sourceverifier-report'

export const FORMATS = [
  { id: 'html', label: 'HTML', ext: 'html', hint: 'Self-contained webpage' },
  { id: 'pdf', label: 'PDF', ext: 'pdf', hint: 'Print-ready document' },
  { id: 'md', label: 'Markdown', ext: 'md', hint: 'LLM-ingestible text' },
  { id: 'docx', label: 'Word', ext: 'docx', hint: 'Editable .docx' },
]
