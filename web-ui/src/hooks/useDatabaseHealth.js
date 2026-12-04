import { useEffect, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useKeyStore } from '../stores/useKeyStore'
import { useAuthStore } from '../stores/useAuthStore'
import { useSettingsStore } from '../stores/useSettingsStore'
import { databaseSettingsSignature, useDatabaseHealthStore } from '../stores/useDatabaseHealthStore'
import { DATABASE_HEALTH_POLL_MS } from '../utils/databaseHealth'

export function useDatabaseHealth() {
  const health = useDatabaseHealthStore()
  const credentials = useKeyStore(useShallow(state => [
    state.keys?.semantic_scholar, state.keys?.google_books, state.keys?.springer_nature, state.keys?.paperclip,
  ]))
  const auth = useAuthStore(useShallow(state => [state.isLoading, state.authRequired, state.user?.id, state.multiuser]))
  const configuration = useSettingsStore(state => databaseSettingsSignature(state.settings))
  const [now, setNow] = useState(Date.now)

  useEffect(() => {
    const [loading, required, userId] = auth
    if (loading || (required && !userId)) {
      useDatabaseHealthStore.getState().invalidate()
      return
    }
    useDatabaseHealthStore.getState().refresh()
  }, [credentials, auth, configuration])

  useEffect(() => {
    const signedIn = () => {
      const state = useAuthStore.getState()
      return !(state.isLoading || (state.authRequired && !state.user))
    }
    const refresh = () => {
      if (!signedIn()) return
      useDatabaseHealthStore.getState().invalidate()
      useDatabaseHealthStore.getState().refresh({ force: true })
    }
    // These ask the server for its stored observation, which it probes again
    // only once it is 24 hours old, so another user's newer check appears
    // here without spending the databases' request quotas. A failed request
    // is not repeated by the clock; opening a view or the window retries.
    const onFocus = () => {
      setNow(Date.now())
      if (signedIn()) useDatabaseHealthStore.getState().refresh()
    }
    const tick = () => {
      const current = Date.now()
      setNow(current)
      const { receivedAt, error, loading } = useDatabaseHealthStore.getState()
      if (receivedAt && !error && !loading && current - receivedAt >= DATABASE_HEALTH_POLL_MS && signedIn()) {
        useDatabaseHealthStore.getState().refresh()
      }
    }
    window.addEventListener('refchecker:api-keys-updated', refresh)
    window.addEventListener('focus', onFocus)
    const clock = window.setInterval(tick, 15000)
    return () => {
      window.removeEventListener('refchecker:api-keys-updated', refresh)
      window.removeEventListener('focus', onFocus)
      window.clearInterval(clock)
    }
  }, [])

  return { ...health, now }
}
