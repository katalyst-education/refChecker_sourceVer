import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useDatabaseHealthStore } from './useDatabaseHealthStore'
import { useAuthStore } from './useAuthStore'
import { useKeyStore } from './useKeyStore'
import { useSettingsStore } from './useSettingsStore'
import * as api from '../utils/api'

vi.mock('../utils/api', () => ({ checkDatabaseHealth: vi.fn() }))

const available = { provider: 'crossref', label: 'CrossRef', status: 'ok', enabled: true }
const snapshot = providers => ({ data: { providers, checked_at: new Date().toISOString() } })

beforeEach(() => {
  vi.clearAllMocks()
  useDatabaseHealthStore.getState().invalidate()
  useAuthStore.setState({ user: null, isLoading: false, authRequired: false, multiuser: false })
  useKeyStore.setState({ keys: {} })
  useSettingsStore.setState({ settings: {} })
})

describe('shared database availability requests', () => {
  it('deduplicates concurrent views and reuses a recent observation', async () => {
    let finish
    api.checkDatabaseHealth.mockImplementation(() => new Promise(resolve => { finish = resolve }))
    const first = useDatabaseHealthStore.getState().refresh()
    const second = useDatabaseHealthStore.getState().refresh()
    expect(second).toBe(first)
    await vi.waitFor(() => expect(finish).toBeTypeOf('function'))
    finish(snapshot([available]))
    await first
    await useDatabaseHealthStore.getState().refresh()
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
    expect(useDatabaseHealthStore.getState().providers).toEqual([available])
  })

  it('asks the server again after a minute without forcing a probe', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      api.checkDatabaseHealth.mockResolvedValue(snapshot([available]))
      await useDatabaseHealthStore.getState().refresh()
      vi.setSystemTime(Date.now() + 59 * 1000)
      await useDatabaseHealthStore.getState().refresh()
      expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(1)
      vi.setSystemTime(Date.now() + 1000)
      await useDatabaseHealthStore.getState().refresh()
      expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(2)
      expect(api.checkDatabaseHealth).toHaveBeenLastCalledWith({ force: false })
      expect(useDatabaseHealthStore.getState().loading).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('performs an explicit refresh while preserving the previous observation', async () => {
    api.checkDatabaseHealth.mockResolvedValue(snapshot([available]))
    await useDatabaseHealthStore.getState().refresh()
    await useDatabaseHealthStore.getState().refresh({ force: true })
    expect(api.checkDatabaseHealth).toHaveBeenLastCalledWith({ force: true })
    expect(api.checkDatabaseHealth).toHaveBeenCalledTimes(2)
  })

  it('discards an old response when credentials change', async () => {
    let finishOld
    api.checkDatabaseHealth.mockImplementationOnce(() => new Promise(resolve => { finishOld = resolve }))
    const old = useDatabaseHealthStore.getState().refresh()
    await vi.waitFor(() => expect(finishOld).toBeTypeOf('function'))
    useKeyStore.setState({ keys: { semantic_scholar: 'replacement-credential' } })
    api.checkDatabaseHealth.mockResolvedValueOnce(snapshot([{ ...available, status: 'rate_limited' }]))
    await useDatabaseHealthStore.getState().refresh()
    finishOld(snapshot([available]))
    await old
    expect(useDatabaseHealthStore.getState().providers[0].status).toBe('rate_limited')
  })

  it('clears another user’s observations before loading the new connection', async () => {
    api.checkDatabaseHealth.mockResolvedValueOnce(snapshot([available]))
    await useDatabaseHealthStore.getState().refresh()
    useAuthStore.setState({ user: { id: 8 }, authRequired: true, multiuser: true })
    api.checkDatabaseHealth.mockRejectedValueOnce(new Error('Sensitive server error'))
    await useDatabaseHealthStore.getState().refresh()
    expect(useDatabaseHealthStore.getState().providers).toEqual([])
    expect(useDatabaseHealthStore.getState().error).toBe('Database availability could not be checked. Verification can continue.')
    expect(useDatabaseHealthStore.getState().error).not.toContain('Sensitive')
  })

  it('retains a same-connection snapshot when refresh fails', async () => {
    api.checkDatabaseHealth.mockResolvedValueOnce(snapshot([available]))
    await useDatabaseHealthStore.getState().refresh()
    api.checkDatabaseHealth.mockRejectedValueOnce(new Error('Network failed'))
    await useDatabaseHealthStore.getState().refresh({ force: true })
    expect(useDatabaseHealthStore.getState().providers).toEqual([available])
    expect(useDatabaseHealthStore.getState().loading).toBe(false)
    expect(useDatabaseHealthStore.getState().error).toBeTruthy()
  })

  it('rejects malformed health responses instead of claiming healthy', async () => {
    api.checkDatabaseHealth.mockResolvedValue({ data: { status: 'healthy' } })
    await useDatabaseHealthStore.getState().refresh()
    expect(useDatabaseHealthStore.getState().error).toBeTruthy()
    expect(useDatabaseHealthStore.getState().providers).toEqual([])
  })
})
