// Single files accepted by the upload endpoint, including files converted
// to text by the server before entering the checking pipeline.
export const SINGLE_UPLOAD_EXTENSIONS = [
  '.pdf', '.txt', '.tex', '.latex', '.bib', '.bbl',
  '.docx', '.odt', '.rtf', '.md', '.markdown', '.html', '.htm',
]

// Part of every question before checks are deleted.
export const DELETES_SOURCE = 'An uploaded file or pasted text is deleted too, unless another check uses it.'

export function hasSingleUploadExtension(name) {
  if (!name) return false
  const lower = name.toLowerCase()
  return SINGLE_UPLOAD_EXTENSIONS.some(extension => lower.endsWith(extension))
}

// Retain the first file as a fallback so the form can show a validation error.
export function preferredDroppedFile(files) {
  return files.find(file => hasSingleUploadExtension(file.name)) || files[0]
}
