export function checkIdFromPath(pathname) {
  const match = /^\/check\/([1-9]\d*)\/?$/.exec(pathname)
  const id = match ? Number(match[1]) : null
  return Number.isSafeInteger(id) ? id : null
}
