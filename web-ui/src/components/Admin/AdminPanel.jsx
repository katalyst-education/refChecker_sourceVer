import { useState, useEffect, useCallback, useRef } from 'react'
import {
  getAdminOverview,
  getAdminUsers,
  getAdminPapers,
  getAdminUserSessions,
  getAdminCheckDetail,
} from '../../utils/api'
import { CloseIcon, RenewIcon } from '../Start/StartIcons'
import StatisticsOverview from './StatisticsOverview'
import { CheckTab, LastUpdated, PapersTab, SessionsTab, UsersTab } from './StatisticsDrilldown'
import { WINDOWS } from './statisticsModel'
import '../Start/StartPage.scss'
import '../Pages/Pages.scss'
import './Statistics.scss'

/**
 * Statistics page (Figma 153:10994), backed by the admin insights API.
 *
 * Drill-down: Overview -> Users -> Sessions -> Checks -> References, plus a
 * flat Papers list for "what has been run through this lately". Sessions are
 * synthesised server-side from check timestamps (there is no sessions table),
 * so a "session" here means one sitting by one user.
 *
 * The data refreshes itself on a timer: an operator leaves this open while
 * watching traffic, and a page that silently goes stale is worse than no
 * page. Refreshes are deliberately quiet — they never raise the loading
 * flag, so the list does not blank out under the reader every 30 seconds.
 *
 * Deliberately shows real names and emails: the whole point is to look at an
 * individual's activity. The pre-existing /api/admin/activity endpoint stays
 * anonymised for the cases that only need aggregates.
 *
 * Access is decided by the caller (App: local operator or admin user menu)
 * and enforced by the API; this component renders nothing while closed.
 */

// Short enough that the numbers track a live run, long enough that an idle
// page is not hammering the database.
const REFRESH_MS = 30000

export default function AdminPanel({ mainId, open, onClose }) {
  const headingRef = useRef(null)
  // Statistics is a page: move focus to its title when it opens.
  useEffect(() => {
    if (open) headingRef.current?.focus()
  }, [open])
  const [tab, setTab] = useState('overview')
  const [days, setDays] = useState(30)
  const [overview, setOverview] = useState(null)
  const [users, setUsers] = useState(null)
  const [papers, setPapers] = useState(null)
  const [selectedUser, setSelectedUser] = useState(null)
  const [sessions, setSessions] = useState(null)
  const [check, setCheck] = useState(null)
  const [checkOrigin, setCheckOrigin] = useState('sessions')
  const [showInactive, setShowInactive] = useState(false)
  const [loading, setLoading] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [updatedAt, setUpdatedAt] = useState(null)
  const [error, setError] = useState(null)
  const loadVersion = useRef(0)

  // A refresh that fires while the user is reading must not blank the panel,
  // so only the first load for a given window raises `loading`.
  const load = useCallback(
    async ({ quiet = false } = {}) => {
      const version = ++loadVersion.current
      if (quiet) setRefreshing(true)
      else setLoading(true)
      setError(null)
      try {
        const [ov, us, pp] = await Promise.all([
          getAdminOverview(days),
          getAdminUsers(days),
          getAdminPapers(days),
        ])
        if (version !== loadVersion.current) return
        setOverview(ov.data)
        setUsers(us.data)
        setPapers(pp.data)
        setUpdatedAt(Date.now())
      } catch (e) {
        if (version === loadVersion.current) setError(e?.response?.data?.detail || e.message || 'Failed to load admin data')
      } finally {
        if (version === loadVersion.current) {
          setLoading(false)
          setRefreshing(false)
        }
      }
    },
    [days]
  )

  useEffect(() => {
    if (open) load()
    return () => { loadVersion.current += 1 }
  }, [open, load])

  // Poll while the panel is open. `loadRef` keeps the interval from being torn
  // down and recreated on every render, which would reset the countdown and,
  // with a fast enough render loop, mean it never actually fires.
  const loadRef = useRef(load)
  useEffect(() => {
    loadRef.current = load
  }, [load])

  useEffect(() => {
    if (!open) return undefined
    const id = setInterval(() => {
      // Drilled-in views own the panel; refreshing under them would be
      // disorienting and the aggregates are not what is being read.
      if (document.visibilityState === 'hidden') return
      loadRef.current({ quiet: true })
    }, REFRESH_MS)
    return () => clearInterval(id)
  }, [open])

  const selectUser = async (user) => {
    setSelectedUser(user)
    setTab('sessions')
    setLoading(true)
    setError(null)
    try {
      const res = await getAdminUserSessions(user.id, days)
      setSessions(res.data.sessions || [])
    } catch (e) {
      setError(e?.response?.data?.detail || e.message || 'Failed to load sessions')
    } finally {
      setLoading(false)
    }
  }

  const selectCheck = async (checkId, origin = 'sessions') => {
    setCheckOrigin(origin)
    setTab('check')
    setLoading(true)
    setError(null)
    try {
      const res = await getAdminCheckDetail(checkId)
      setCheck(res.data)
    } catch (e) {
      setError(e?.response?.data?.detail || e.message || 'Failed to load check')
    } finally {
      setLoading(false)
    }
  }

  if (!open) return null

  // While drilled into a check, keep the tab it was opened from lit, so the
  // tabs still say where "back" leads.
  const usersTabActive =
    tab === 'users' || tab === 'sessions' || (tab === 'check' && checkOrigin === 'sessions')
  const papersTabActive = tab === 'papers' || (tab === 'check' && checkOrigin === 'papers')
  const TABS = [
    { id: 'overview', label: 'Overview', active: tab === 'overview' },
    { id: 'users', label: 'Users', active: usersTabActive },
    { id: 'papers', label: 'Papers', active: papersTabActive },
  ]

  return (
    <main id={mainId} className="sv-page sv-stats" aria-labelledby="statistics-heading">
      <div className="sv-page__column">
        <div className="sv-page__head sv-stats__head">
          <div className="sv-page__heading sv-stats__heading">
            <h1 id="statistics-heading" className="sv-page__title" tabIndex={-1} ref={headingRef}>Statistics</h1>
            <p className="sv-page__lead">How SourceVerifier is used on this server.</p>
            <p className="sv-page__lead">Totals sum the saved checks in the selected time window: reference-list entries per check for References and Verified, and recorded findings for Errors and Warnings. None of them counts distinct library works.</p>
          </div>
          <div className="sv-stats__controls">
            <LastUpdated at={updatedAt} refreshing={refreshing} />
            <button type="button" className="no-hover-fx sv-stats__refresh" onClick={() => load({ quiet: true })} disabled={refreshing || loading}
              aria-label="Refresh admin data" title="Refresh now"><RenewIcon size={16} /></button>
            <div className="sv-stats__range" role="group" aria-label="Time window">
              {WINDOWS.map((w) => (
                <button key={w.value} type="button" className="no-hover-fx sv-stats__range-item" aria-pressed={days === w.value}
                  onClick={() => setDays(w.value)}>{w.label}</button>
              ))}
            </div>
            {onClose && (
              <button type="button" className="no-hover-fx sv-page__close" onClick={onClose} aria-label="Close statistics" title="Close statistics">
                <CloseIcon size={20} />
              </button>
            )}
          </div>
        </div>

        <div className="sv-stats__tabs">
          {TABS.map((t) => (
            <button key={t.id} type="button" className="no-hover-fx sv-stats__tab" onClick={() => setTab(t.id)} aria-pressed={t.active}>{t.label}</button>
          ))}
        </div>

        <div className="sv-stats__content">
          {error && <p role="alert" className="sv-page__alert">{error}</p>}
          {loading && (tab === 'overview' || tab === 'papers') && <p role="status" className="sv-page__status">Loading…</p>}
          {tab === 'overview' && !loading && <StatisticsOverview overview={overview} />}
          {tab === 'papers' && !loading && (
            <PapersTab data={papers} onSelectCheck={(id) => selectCheck(id, 'papers')} />
          )}
          {tab === 'users' && (
            <UsersTab
              data={users}
              onSelectUser={selectUser}
              showInactive={showInactive}
              onToggleInactive={() => setShowInactive((v) => !v)}
            />
          )}
          {tab === 'sessions' && (
            <SessionsTab
              sessions={sessions}
              loading={loading}
              user={selectedUser}
              onSelectCheck={(id) => selectCheck(id, 'sessions')}
              onBack={() => setTab('users')}
            />
          )}
          {tab === 'check' && (
            <CheckTab
              check={check}
              loading={loading}
              origin={checkOrigin}
              onBack={() => setTab(checkOrigin)}
            />
          )}
        </div>
      </div>
    </main>
  )
}
