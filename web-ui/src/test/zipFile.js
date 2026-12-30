/** A real, uncompressed ZIP for tests. The checksums are left out; only the directory is read in the browser. */
export function zipFile(name, members, { comment = '', encrypted = [] } = {}) {
  const encoder = new TextEncoder()
  const parts = []
  const directory = []
  let offset = 0
  for (const [path, content] of Object.entries(members)) {
    const label = encoder.encode(path)
    const data = encoder.encode(content)
    const header = (signature, length, fields) => {
      const view = new DataView(new ArrayBuffer(length))
      view.setUint32(0, signature, true)
      for (const [at, value, wide] of fields) view[wide ? 'setUint32' : 'setUint16'](at, value, true)
      return new Uint8Array(view.buffer)
    }
    const flags = 0x800 | (encrypted.includes(path) ? 1 : 0)
    const local = header(0x04034b50, 30, [[6, flags], [18, data.length, true], [22, data.length, true], [26, label.length]])
    directory.push(header(0x02014b50, 46, [[8, flags], [20, data.length, true], [24, data.length, true], [28, label.length], [42, offset, true]]), label)
    parts.push(local, label, data)
    offset += local.length + label.length + data.length
  }
  const size = directory.reduce((sum, part) => sum + part.length, 0)
  const end = new DataView(new ArrayBuffer(22))
  const count = Object.keys(members).length
  end.setUint32(0, 0x06054b50, true)
  end.setUint16(8, count, true)
  end.setUint16(10, count, true)
  end.setUint32(12, size, true)
  end.setUint32(16, offset, true)
  end.setUint16(20, comment.length, true)
  return new File([...parts, ...directory, new Uint8Array(end.buffer), comment], name)
}
