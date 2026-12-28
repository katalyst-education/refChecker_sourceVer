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

  const queue = useRef(Promise.resolve())
  const waiting = useRef(0)
  // The choice of the user is shown at once, not when it is stored.
  const [chosen, setChosen] = useState({})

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
    let timer
    // The next question waits for the answer, however long it takes.
    const ask = async () => {
      await load()
      if (timer) timer = setTimeout(ask, READING_DELAY)
    }
    timer = setTimeout(ask, READING_DELAY)
    return () => {
      clearTimeout(timer)
      timer = null
    }
  }, [reading, load])

  /** Changes are stored one after the other, so that the last one wins. */
  const change = (request, message) => {
    waiting.current += 1
    setBusy(true)
    setError('')
    const run = async () => {
      let answer = null
      try {
        answer = (await request()).data ?? true
      } catch (failure) {
        const detail = failure?.response?.data?.detail
        setError(message + (typeof detail === 'string' ? ' ' + detail : ' Try again.'))
      }
      await load()
      waiting.current -= 1
      if (!waiting.current) {
        setBusy(false)
        setChosen({})
      }
      return answer
    }
    queue.current = queue.current.then(run)
    return queue.current
  }

  return {
    files: data?.files.map(file => (file.id in chosen ? { ...file, reference: chosen[file.id], match: { state: 'chosen', reason: '', candidates: [] } } : file)) ?? null,
    limits: data?.limits,
    busy, error,
    add: files => {
      const form = new FormData()
      for (const file of files) form.append('reference_files', file, file.name)
      return change(() => api.addCheckAttachments(checkId, form), 'The files could not be added.')
    },
    remove: file => change(() => api.removeCheckAttachment(checkId, file.id), 'The file could not be removed.'),
    assign: (file, refUid) => {
      setChosen(current => ({ ...current, [file.id]: refUid }))
      return change(() => api.assignCheckAttachment(checkId, file.id, refUid), 'The assignment could not be saved.')
    },
  }
}
