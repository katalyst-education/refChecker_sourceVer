import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../utils/api'
import { logger } from '../utils/logger'

const READING_DELAY = 1000

/**
 * Reference files of a check with the reference each belongs to. `revision`
 * changes with the reference list, on which the assignments depend. `files`
 * stays null for a reader who may not see them.
 */
export default function useCheckAttachments(checkId, revision) {
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const latest = useRef(0)

  const load = useCallback(async () => {
    const request = ++latest.current
    try {
      const response = await api.getCheckAttachments(checkId)
      if (request === latest.current) setData(Array.isArray(response.data?.files) ? response.data : null)
    } catch (failure) {
      if (request !== latest.current) return
      if (failure?.response?.status === 404) setData(null)
      else logger.warn('Attachments', 'The reference files could not be loaded', failure?.message)
    }
  }, [checkId])

  useEffect(() => {
    if (!(checkId > 0)) return undefined
    load()
    return () => { latest.current += 1 }
  }, [checkId, revision, load])

  const reading = !!data?.files.some(file => file.match.state === 'reading')
  useEffect(() => {
    if (!reading) return undefined
    const timer = setInterval(load, READING_DELAY)
    return () => clearInterval(timer)
  }, [reading, load])

  const change = async (request, message) => {
    setBusy(true)
    setError('')
    try {
      const { data: answer } = await request()
      await load()
      return answer ?? true
    } catch (failure) {
      const detail = failure?.response?.data?.detail
      setError(message + (typeof detail === 'string' ? ' ' + detail : ' Try again.'))
      await load()
      return null
    } finally {
      setBusy(false)
    }
  }

  return {
    files: data?.files ?? null,
    limits: data?.limits,
    busy, error,
    add: files => {
      const form = new FormData()
      for (const file of files) form.append('reference_files', file, file.name)
      return change(() => api.addCheckAttachments(checkId, form), 'The files could not be added.')
    },
    remove: file => change(() => api.removeCheckAttachment(checkId, file.id), 'The file could not be removed.'),
    assign: (file, refUid) => change(() => api.assignCheckAttachment(checkId, file.id, refUid), 'The assignment could not be saved.'),
  }
}
