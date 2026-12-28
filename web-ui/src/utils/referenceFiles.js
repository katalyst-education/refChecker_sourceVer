// Reference files chosen for a check that has not started yet. The server decides
// in the end; this shows the same decisions before anything is uploaded.

const MB = 1024 * 1024
// null: no limit. An operator can set limits; the server then decides.
export const DEFAULT_LIMITS = { files: null, file_bytes: null, total_bytes: null }
export const ACCEPTED_FILES = '.pdf,.docx,.html,.htm,.zip'
const TYPES = { pdf: 'PDF', docx: 'DOCX', html: 'HTML', htm: 'HTML' }
const UNSUPPORTED = 'Only PDF, DOCX and HTML files can be attached.'
const CLUTTER = new Set(['.DS_Store', 'Thumbs.db', 'desktop.ini'])

export const limitsText = ({ files, file_bytes }) => {
  const parts = [file_bytes && Math.floor(file_bytes / MB) + ' MB per file', files && files + ' files per check'].filter(Boolean)
  return parts.length ? 'Up to ' + parts.join(' and ') + '.' : ''
}
export const totalSize = files => files.reduce((sum, file) => sum + file.size, 0)

const baseName = path => path.split(/[/\\]/).pop()
const typeOf = name => (name.includes('.') ? TYPES[name.split('.').pop().toLowerCase()] : undefined)
const isZip = file => file.name.toLowerCase().endsWith('.zip')

function decodeName(bytes, isUtf8) {
  try {
    return new TextDecoder('utf-8', { fatal: true }).decode(bytes)
  } catch {
    return new TextDecoder(isUtf8 ? 'utf-8' : 'windows-1252').decode(bytes)
  }
}

/**
 * Entries of a ZIP from its directory at the end of the file, in the order the
 * server counts them. Nothing is unpacked. Throws for a file it cannot read.
 */
export async function readZipEntries(file) {
  const tail = new Uint8Array(await file.slice(Math.max(0, file.size - 65557)).arrayBuffer())
  const end = new DataView(tail.buffer)
  let at = tail.length - 22
  while (at >= 0 && end.getUint32(at, true) !== 0x06054b50) at -= 1
  if (at < 0) throw new Error('Not a ZIP archive')
  const count = end.getUint16(at + 10, true)
  const size = end.getUint32(at + 12, true)
  const directoryEnd = file.size - tail.length + at
  if (count === 0xffff || size > directoryEnd) throw new Error('Unsupported ZIP archive')
  const view = new DataView(await file.slice(directoryEnd - size, directoryEnd).arrayBuffer())
  const entries = []
  let position = 0
  for (let index = 0; index < count; index += 1) {
    if (view.getUint32(position, true) !== 0x02014b50) throw new Error('Damaged ZIP archive')
    const flags = view.getUint16(position + 8, true)
    const nameLength = view.getUint16(position + 28, true)
    entries.push({
      index,
      path: decodeName(new Uint8Array(view.buffer, position + 46, nameLength), (flags & 0x800) !== 0),
      size: view.getUint32(position + 24, true),
      encrypted: (flags & 1) !== 0,
    })
    position += 46 + nameLength + view.getUint16(position + 30, true) + view.getUint16(position + 32, true)
  }
  if (position !== size) throw new Error('Damaged ZIP archive')
  return entries
}

function refusal({ name, path = '', size, encrypted }, limits) {
  if (/^([/\\]|[A-Za-z]:)/.test(path) || path.split(/[/\\]/).includes('..')) return 'The path points outside the archive.'
  if (!typeOf(name)) return UNSUPPORTED
  if (encrypted) return 'The file is password-protected.'
  if (size === 0) return 'The file is empty.'
  if (limits.file_bytes && size > limits.file_bytes) return 'The file is larger than ' + Math.floor(limits.file_bytes / MB) + ' MB.'
  return null
}

let nextId = 1

/** Chosen files as list entries. `draft` are the entries already in the list. */
export async function draftReferenceFiles(chosen, draft = [], limits = DEFAULT_LIMITS) {
  const added = []
  const rejected = []
  const consider = (item, source, archive = null) => {
    const reason = refusal(item, limits)
      ?? (limits.files && draft.length + added.length >= limits.files ? 'A check can have at most ' + limits.files + ' reference files.' : null)
      ?? (limits.total_bytes && totalSize(draft) + totalSize(added) + item.size > limits.total_bytes
        ? 'More than ' + Math.floor(limits.total_bytes / MB) + ' MB in one upload are not possible.' : null)
    if (reason) rejected.push({ name: item.name, archive, reason })
    else added.push({ id: nextId++, name: item.name, type: typeOf(item.name), size: item.size, archive, source, entry: item.index })
  }
  for (const file of chosen) {
    if (!isZip(file)) {
      consider(file, file)
      continue
    }
    try {
      const entries = await readZipEntries(file)
      const relevant = entries.filter(({ path }) => !/[/\\]$/.test(path) && !path.split(/[/\\]/).includes('__MACOSX') && !CLUTTER.has(baseName(path)))
      if (!relevant.length) rejected.push({ name: file.name, archive: null, reason: 'The ZIP archive has no files.' })
      for (const entry of relevant) consider({ ...entry, name: baseName(entry.path) }, { file, count: entries.length }, file.name)
    } catch {
      rejected.push({ name: file.name, archive: null, reason: 'The ZIP archive could not be read.' })
    }
  }
  return { added, rejected }
}

/** Adds the list to the request that starts the check. Entries that are not in the list are left out of their ZIP. */
export function appendReferenceFiles(formData, draft) {
  const uploads = []
  const skip = {}
  for (const item of draft) {
    const file = item.archive == null ? item.source : item.source.file
    let upload = uploads.indexOf(file)
    if (upload < 0) {
      upload = uploads.push(file) - 1
      if (item.archive != null) skip[upload] = new Set(Array.from({ length: item.source.count }, (_, index) => index))
    }
    if (item.archive != null) skip[upload].delete(item.entry)
  }
  for (const file of uploads) formData.append('reference_files', file, file.name)
  const skipped = Object.entries(skip).filter(([, entries]) => entries.size)
  if (skipped.length) formData.append('reference_skip', JSON.stringify(Object.fromEntries(skipped.map(([upload, entries]) => [upload, [...entries]]))))
}
