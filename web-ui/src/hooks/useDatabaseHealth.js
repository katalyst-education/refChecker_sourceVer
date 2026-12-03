import { useEffect, useState } from 'react'
import { useShallow } from 'zustand/react/shallow'
import { useKeyStore } from '../stores/useKeyStore'
import { useAuthStore } from '../stores/useAuthStore'
import { useSettingsStore } from '../stores/useSettingsStore'
import { databaseSettingsSignature, useDatabaseHealthStore } from '../stores/useDatabaseHealthStore'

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
    const refresh = () => {
      const state = useAuthStore.getState()
      if (state.isLoading || (state.authRequired && !state.user)) return
      useDatabaseHealthStore.getState().invalidate()
      useDatabaseHealthStore.getState().refresh({ force: true })
    }
    // Returning to the window only updates the displayed age. A new check is
    // started by hand ("Check again"), so that switching windows does not use
    // up the databases' request quotas.
    const onFocus = () => setNow(Date.now())
    window.addEventListener('refchecker:api-keys-updated', refresh)
    window.addEventListener('focus', onFocus)
    const clock = window.setInterval(() => setNow(Date.now()), 15000)
    return () => {
      window.removeEventListener('refchecker:api-keys-updated', refresh)
      window.removeEventListener('focus', onFocus)
      window.clearInterval(clock)
    }
  }, [])

  return { ...health, now }
}
