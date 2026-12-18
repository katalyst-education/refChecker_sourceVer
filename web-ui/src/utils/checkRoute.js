export function checkIdFromPath(pathname) {
  const match = /^\/check\/([1-9]\d*)\/?$/.exec(pathname)
  const id = match ? Number(match[1]) : null
  return Number.isSafeInteger(id) ? id : null
}

export function batchIdFromPath(pathname) {
  return /^\/batch\/([A-Za-z0-9_-]+)\/?$/.exec(pathname)?.[1] ?? null
}

const shellPages = new Map([
  ['/folders', 'folders'], ['/library', 'library'], ['/stats', 'statistics'],
  ['/settings', 'settings'], ['/help', 'help'],
])

export function appPageFromPath(pathname) {
  if (pathname === '/' || checkIdFromPath(pathname) !== null || batchIdFromPath(pathname) !== null) return 'checks'
  return shellPages.get(pathname.replace(/\/$/, '')) ?? 'not-found'
}
