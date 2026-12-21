// Area 4 production smoke: Reference library, Settings, Statistics and
// My folders at 1440 and 390 px, with their empty, filtered, dialog and error
// states. Fixture copy follows the Figma frames (area4-spec). Called from
// verify-carbon-shell.mjs; every API answer below is a fixture.

const LIBRARY = [
  ['verified', 'Attention is all you need', ['Vaswani, A.', 'Shazeer, N.', 'Parmar, N.', 'Uszkoreit, J.'], 2017, 'NeurIPS', 'Semantic Scholar', 14, 'ICDTE_DE5031_Bigler_chatti.docx'],
  ['verified', 'Visible learning: a synthesis of over 800 meta-analyses', ['Hattie, J.'], 2009, 'Routledge', 'OpenLibrary', 11, 'Hausarbeit_Braun_KI_Feedback.docx'],
  ['verified', 'ChatGPT for good? On opportunities and challenges of large language models for education', ['Kasneci, E.', 'Sessler, K.', 'Küchemann, S.', 'Bannert, M.'], 2023, 'Learning and Individual Differences', 'Crossref', 9, 'Hausarbeit_KI_in_der_Lehre.pdf'],
  ['verified', 'From game design elements to gamefulness: defining "gamification"', ['Deterding, S.', 'Dixon, D.', 'Khaled, R.', 'Nacke, L.'], 2011, 'MindTrek', 'DBLP', 7, 'Hausarbeit_Keller_Gamification.pdf'],
  ['unverified', 'Digitale Lernplattformen im Hochschulalltag', ['Meier, T.', 'Vogt, L.'], 2021, '', '', 1, 'Hausarbeit_Yilmaz_Lernplattformen.docx'],
  ['verified', 'The power of feedback', ['Hattie, J.', 'Timperley, H.'], 2007, 'Review of Educational Research', 'Crossref', 6, 'Hausarbeit_Braun_KI_Feedback.docx'],
  ['verified', 'Multimedia learning', ['Mayer, R. E.'], 2009, 'Cambridge University Press', 'OpenAlex', 5, 'Hausarbeit_Aydin_Erklaervideos.pdf'],
  ['verified', 'BERT: pre-training of deep bidirectional transformers for language understanding', ['Devlin, J.', 'Chang, M.-W.', 'Lee, K.', 'Toutanova, K.'], 2019, 'NAACL', 'ACL Anthology', 4, 'Literature_Review_Draft_v3.tex'],
  ['unverified', 'Podcasts als Lernmedium in der Lehrerbildung', ['Hofer, S.'], 2020, '', '', 1, 'Hausarbeit_Novak_Podcasts.pdf'],
].map(([status, title, authors, year, venue, matched_db, times_seen, paper], index) => ({
  identity_key: 'ref-' + index, status, title, authors: JSON.stringify(authors), year, venue, matched_db, times_seen,
  doi: status === 'verified' ? '10.1000/ref' + index : null, last_seen_check_id: 100 + index, last_seen_paper_title: paper,
}))

const refs = (spec) => Object.entries(spec).flatMap(([status, n]) => Array.from({ length: n }, (_, i) => ({
  ref_uid: status + i, title: status + ' ' + i, status, correction_applied: status === 'corrected' ? true : undefined,
  errors: status === 'error' ? [{ error_type: 'year' }] : status === 'unverified' ? [{ error_type: 'unverified' }] : [],
  warnings: status === 'warning' ? [{ warning_type: 'venue' }] : [],
}))).map(ref => (ref.status === 'corrected' ? { ...ref, status: 'verified' } : ref))

// Documents of "Seminar Medienpädagogik" (frame 134:5369 ff.).
const DOCUMENTS = [
  [201, 'Hausarbeit_Schmidt_Medienkompetenz.pdf', { unverified: 5, warning: 1, corrected: 3, verified: 25 }],
  [202, 'Hausarbeit_Yilmaz_Lernplattformen.docx', { unverified: 3, corrected: 2, verified: 26 }],
  [203, 'Hausarbeit_Keller_Gamification.pdf', { warning: 2, corrected: 4, verified: 23 }],
  [204, 'Hausarbeit_Novak_Podcasts.pdf', { warning: 1, corrected: 3, verified: 23 }],
  [205, 'Hausarbeit_Braun_KI_Feedback.docx', { corrected: 3, verified: 29 }],
  [206, 'Hausarbeit_Aydin_Erklaervideos.pdf', { corrected: 2, verified: 26 }],
].map(([id, paper_title, spec]) => {
  const results = refs(spec)
  return { id, paper_title, status: 'completed', source_type: 'file', timestamp: '2026-12-03T09:00:00Z', total_refs: results.length, results }
})

const FOLDERS = [
  { id: 1, name: 'Seminar Medienpädagogik', term: 'Winter term 2026/27', note: null, check_count: 6 },
  { id: 2, name: 'Wissenschaftliches Arbeiten', term: 'Winter term 2026/27', note: null, check_count: 24 },
  { id: 3, name: 'Bachelor-Kolloquium', term: 'Summer term 2026', note: null, check_count: 11 },
]

const HEIGHTS = [46, 69, 61, 23, 15, 85, 108, 92, 77, 100, 31, 15, 69, 92, 115, 85, 100, 38, 23, 92, 123, 108, 138, 115, 46, 31, 100, 131, 146, 92]
const OVERVIEW = {
  window_days: 30,
  totals: { total_users: 42, active_users: 31, checks: 318, distinct_papers: 291, references_checked: 11204, references_verified: 9860,
    errors: 412, warnings: 655, unverified: 277, verified_rate: 88, avg_references_per_check: 35.2, avg_duration_ms: 160000 },
  daily: HEIGHTS.map((height, i) => {
    const date = new Date(Date.UTC(2026, 10, 11 + i))
    return { day: date.toISOString().slice(0, 10), checks: Math.round(height / 7.7), users: 3, references_checked: Math.round(height / 7.7) * 35 }
  }),
  breakdowns: {
    source_types: [{ name: 'file', count: 226 }, { name: 'batch', count: 64 }, { name: 'text', count: 28 }],
    extraction_methods: [{ name: 'regex', count: 204 }, { name: 'llm', count: 114 }],
    models: [{ name: 'vllm / ds41', count: 264 }, { name: 'gpt-4.1-mini', count: 38 }, { name: 'Other', count: 16 }],
    failure_classes: [{ name: 'timeout', count: 14 }, { name: 'unreadable_file', count: 9 }, { name: 'other', count: 6 }],
  },
}
const USERS = {
  window_days: 30, counts: { total_users: 42, active_users: 31, never_checked_users: 6, idle_users: 5 }, unattributed: { checks: 0 },
  users: [
    { id: 7, name: 'Ada Lovelace', email: 'ada@example.org', provider: 'github', is_admin: true, checks: 22, references_checked: 804, last_check_at: '2026-12-10 10:00:00', lifetime_checks: 60, lifetime_last_check_at: '2026-12-10 10:00:00' },
    { id: 8, name: 'Grace Hopper', email: 'grace@example.org', provider: 'google', is_admin: false, checks: 9, references_checked: 310, last_check_at: '2026-12-09 08:30:00', lifetime_checks: 12, lifetime_last_check_at: '2026-12-09 08:30:00' },
  ],
}
const PAPERS = {
  window_days: 30, total_papers: 2, truncated: false,
  papers: [
    { paper_id: 'p1', latest_check_id: 201, title: 'Hausarbeit_Schmidt_Medienkompetenz.pdf', last_checked_at: '2026-12-03 09:00:00', checks: 2, checked_by: 1, user: { name: 'Ada Lovelace' }, source_type: 'file', status: 'completed', total_refs: 34, refs_verified: 28, errors: 5, warnings: 1 },
    { paper_id: 'p2', latest_check_id: 202, title: 'Attention is all you need', last_checked_at: '2026-12-02 15:00:00', checks: 1, checked_by: 1, user: { name: 'Grace Hopper' }, source_type: 'url', url: 'https://arxiv.org/abs/1706.03762', status: 'completed', total_refs: 40, refs_verified: 40, errors: 0, warnings: 0 },
  ],
}
const SETTINGS = {
  extraction_mode: { value: 'cascade', type: 'string' },
  max_concurrent_checks: { value: '6', type: 'number', min: 1, max: 20 },
  db_path: { value: '', type: 'string' },
  cache_dir: { value: '', type: 'string' },
}

export async function verifyArea4(page, { expect, checkA11y, shot }) {
  const state = { library: 'full', libraryRows: [...LIBRARY], folders: 'full', statistics: 'full', calls: { remove: 0, clearCache: 0, saveCache: 0 } }
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const path = decodeURIComponent(url.pathname)
    const method = request.method()
    const json = (body, status = 200) => route.fulfill({ status, json: body })
    if (path === '/api/auth/providers') return json({ providers: [] })
    if (path === '/api/llm-configs') return json([{ id: 1, name: 'Local vLLM', provider: 'vllm', model: 'ds41', is_default: true, has_key: true }])
    if (path === '/api/history') return json(DOCUMENTS)
    if (path === '/api/databases/health') return json({ checked_at: new Date().toISOString(), providers: [
      { provider: 'crossref', label: 'Crossref', status: 'ok', enabled: true },
      { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'timeout', enabled: true, detail: 'No answer within 20 seconds.' },
    ] })
    if (path === '/api/version') return json({ version: '0.9.3' })
    if (path === '/api/settings') return json(SETTINGS)
    if (path === '/api/settings/cache_dir' && method === 'PUT') {
      state.calls.saveCache += 1
      return json({ message: 'Cache directory saved.', value: request.postDataJSON().value })
    }
    if (path === '/api/admin/cache-files' && method === 'DELETE') { state.calls.clearCache += 1; return json({ message: 'ok' }) }
    if (path === '/api/references/seen' && method === 'GET') {
      if (state.library === 'error') return json({ detail: 'The library database is locked.' }, 500)
      if (state.library === 'empty') return json({ total: 0, matched: 0, counts: { all: 0, verified: 0, unverified: 0 }, items: [], recent_growth: { last_24_hours: 0, last_7_days: 0 } })
      const q = (url.searchParams.get('q') || '').toLowerCase()
      const status = url.searchParams.get('status')
      const searched = state.libraryRows.filter(row => !q || (row.title + row.authors).toLowerCase().includes(q))
      const items = searched.filter(row => !status || (status === 'verified') === (row.status === 'verified'))
      // The fixture holds one page; totals are those of the design while nothing is searched.
      const removed = LIBRARY.length - state.libraryRows.length
      const counts = q
        ? { all: searched.length, verified: searched.filter(row => row.status === 'verified').length, unverified: searched.filter(row => row.status !== 'verified').length }
        : { all: 1284 - removed, verified: 1231 - removed, unverified: 53 }
      return json({ total: 1284 - removed, matched: q ? items.length : counts[status || 'all'], counts, items,
        recent_growth: { last_24_hours: 12, last_7_days: 36 }, db_path: '/data/sourceverifier/cache/refchecker.db' })
    }
    if (path.startsWith('/api/references/seen/') && method === 'DELETE') {
      state.calls.remove += 1
      state.libraryRows = state.libraryRows.filter(row => row.identity_key !== path.split('/').pop())
      return json({ removed: true })
    }
    if (path === '/api/admin/insights/overview') {
      if (state.statistics === 'error') return json({ detail: 'Admin access required' }, 403)
      if (state.statistics === 'empty') return json({ window_days: 7, totals: {}, daily: [], breakdowns: {} })
      return json({ ...OVERVIEW, window_days: Number(url.searchParams.get('days')) })
    }
    if (path === '/api/admin/insights/users') return state.statistics === 'error' ? json({ detail: 'Admin access required' }, 403) : json(USERS)
    if (path === '/api/admin/insights/papers') return state.statistics === 'error' ? json({ detail: 'Admin access required' }, 403) : json(PAPERS)
    if (path === '/api/folders') return json(state.folders === 'empty' ? [] : FOLDERS)
    if (path === '/api/folders/1/checks') return json(DOCUMENTS.map(({ id, paper_title, status, total_refs, timestamp }) => ({ id, paper_title, status, total_refs, timestamp })))
    return json({ detail: 'Not in the Area 4 fixture' }, 404)
  })

  const noOverflow = async (label) => {
    const deltas = await page.evaluate(() => [document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ...[...document.querySelectorAll('main, .sv-page, .sv-page__column')].filter(el => el.offsetParent !== null).map(el => el.scrollWidth - el.clientWidth)])
    if (deltas.some(delta => delta > 0)) throw new Error('Horizontal overflow, ' + label + ': ' + deltas.join(','))
  }
  const desktop = async () => { await page.setViewportSize({ width: 1440, height: 900 }) }
  const phone = async () => { await page.setViewportSize({ width: 390, height: 844 }) }
  const sections = page.getByRole('navigation', { name: 'SourceVerifier sections' })
  const drawerTo = async (name) => {
    await page.getByRole('button', { name: 'Open menu' }).click()
    await page.locator('.sidebar-drawer').getByRole('button', { name }).click()
  }

  // ---- Reference library -------------------------------------------------
  await desktop()
  await page.reload()
  await sections.getByRole('button', { name: 'Reference library' }).click()
  const library = page.getByRole('main', { name: 'SourceVerifier check workspace' })
  await expect(library.getByRole('heading', { level: 1, name: 'Reference library' })).toBeVisible()
  await expect(page.getByRole('heading', { level: 1 })).toHaveText('Reference library')
  const table = library.getByRole('table', { name: 'References' })
  await expect(table.getByRole('columnheader')).toHaveText(['Status', 'Reference', 'Found in', 'Seen', 'Last seen in', 'Actions'])
  await expect(table.locator('.sv-library__row')).toHaveCount(9)
  const pills = library.getByRole('group', { name: 'Status' })
  await expect(pills.getByRole('button', { name: 'All 1,284' })).toHaveAttribute('aria-pressed', 'true')
  await expect(library.getByText('+12 in the last 24 hours · +36 in the last 7 days')).toBeVisible()
  await expect(table.getByText('Vaswani, A., Shazeer, N., Parmar, N. et al. · 2017 · NeurIPS')).toBeVisible()
  await expect(table.getByText('Hofer, S. · 2020 · no record found')).toBeVisible()
  await expect(library.getByText('1–9 of 1,284 references')).toBeVisible()
  await expect(library.getByRole('button', { name: 'Previous' })).toBeDisabled()
  // Exact shared tokens: page background, title size, IBM Plex Sans.
  const look = await library.getByRole('heading', { level: 1 }).evaluate((title) => {
    const style = getComputedStyle(title)
    return [style.fontSize, style.lineHeight, style.fontWeight, style.fontFamily.split(',')[0].replace(/["']/g, ''),
      getComputedStyle(title.closest('.sv-page')).backgroundColor, document.fonts.check('14px "IBM Plex Sans"')]
  })
  expect(look).toEqual(['32px', '40px', '400', 'IBM Plex Sans', 'rgb(244, 244, 244)', true])
  await expect(pills.getByRole('button', { name: 'All 1,284' })).toHaveCSS('background-color', 'rgb(53, 75, 138)')
  await expect(table.locator('.sv-library__header')).toHaveCSS('background-color', 'rgb(232, 232, 232)')
  await noOverflow('library 1440')
  await checkA11y(page, 'Reference library', 'main')
  await shot(page, 'library-1440')

  await pills.getByRole('button', { name: 'Unverified 53' }).click()
  await expect(table.locator('.sv-library__row')).toHaveCount(2)
  await expect(pills.getByRole('button', { name: 'Unverified 53' })).toHaveAttribute('aria-pressed', 'true')
  await shot(page, 'library-1440-unverified')
  await pills.getByRole('button', { name: 'All 1,284' }).click()
  const search = library.getByRole('searchbox', { name: 'Search by title, author, venue, year or DOI' })
  await search.fill('hattie')
  await expect(table.locator('.sv-library__row')).toHaveCount(2)
  await expect(pills.getByRole('button', { name: 'All 2' })).toBeVisible()
  await search.fill('no such reference')
  await expect(table.getByText('No references match this search.')).toBeVisible()
  await checkA11y(page, 'Reference library, no matches', 'main')
  await shot(page, 'library-1440-no-results')
  await search.fill('')
  await expect(table.locator('.sv-library__row')).toHaveCount(9)

  const remove = table.getByRole('button', { name: 'Remove “Podcasts als Lernmedium in der Lehrerbildung” from the library' })
  await remove.focus()
  await page.keyboard.press('Enter')
  const removeDialog = page.getByRole('dialog', { name: 'Remove reference' })
  await expect(removeDialog.getByText(/Your checks stay as they are/)).toBeVisible()
  await checkA11y(page, 'Remove reference dialog', '.sv-dialog')
  await shot(page, 'library-1440-remove-dialog')
  await removeDialog.getByRole('button', { name: 'Remove reference' }).click()
  await expect(table.locator('.sv-library__row')).toHaveCount(8)
  if (state.calls.remove !== 1) throw new Error('Expected one removal request, got ' + state.calls.remove)
  await expect(library.getByText('1–8 of 1,283 references')).toBeVisible()

  await phone()
  await expect(table.locator('.sv-library__row').first()).toBeVisible()
  await noOverflow('library 390')
  await checkA11y(page, 'Reference library 390', 'main')
  await shot(page, 'library-390')

  state.library = 'error'
  await desktop()
  await library.getByRole('button', { name: 'Refresh' }).click()
  await expect(library.getByRole('alert')).toContainText('The library database is locked.')
  await checkA11y(page, 'Reference library, error', 'main')
  await shot(page, 'library-1440-error')
  state.library = 'empty'
  await library.getByRole('button', { name: 'Try again' }).click()
  await expect(library.getByRole('heading', { level: 3, name: 'Your library is empty' })).toBeVisible()
  await expect(library.getByRole('searchbox')).toHaveCount(0)
  await expect(library.getByRole('table')).toHaveCount(0)
  await expect(library.locator('.sv-empty-panel')).toHaveCSS('border-top-style', 'dashed')
  await expect(library.getByRole('button', { name: 'Add references from earlier checks' })).toBeVisible()
  await expect(library.getByRole('button', { name: 'Clear library' })).toHaveCount(0)
  await checkA11y(page, 'Reference library, empty', 'main')
  await shot(page, 'library-1440-empty')
  await phone()
  await noOverflow('library empty 390')
  await shot(page, 'library-390-empty')
  await desktop()
  await library.getByRole('button', { name: 'Check a document' }).click()
  await expect(sections.getByRole('button', { name: 'Recent checks' })).toHaveAttribute('aria-current', 'page')
  await expect(page.getByRole('heading', { level: 1, name: 'Check a document' })).toBeVisible()
  state.library = 'full'
  state.libraryRows = [...LIBRARY]
  console.log('Production Reference library: table, server filter and search, pager, remove dialog, error, empty state, 390 px passed')

  // ---- Settings ----------------------------------------------------------
  const rail = page.getByRole('navigation', { name: 'Application' })
  await rail.getByRole('button', { name: 'Settings' }).click()
  const settings = page.getByRole('main', { name: 'Settings' })
  await expect(settings.getByRole('heading', { level: 1, name: 'Settings' })).toBeFocused()
  await expect(rail.getByRole('button', { name: 'Settings' })).toHaveAttribute('aria-current', 'page')
  await expect(sections.locator('[aria-current="page"]')).toHaveCount(0)
  const settingsNav = settings.getByRole('navigation', { name: 'Settings sections' })
  await expect(settingsNav.getByRole('button')).toHaveText(['General', 'Language models', 'API keys', 'Accounts & teams'])
  await expect(settingsNav.getByRole('button', { name: 'General' })).toHaveAttribute('aria-current', 'page')
  await expect(settings.getByRole('heading', { level: 3 })).toHaveText(['Authenticated sources', 'Theme', 'Reference extraction', 'Concurrent checks',
    'Local reference databases', 'Cache directory', 'Diagnostics', 'Clear cached files'])
  await expect(settings.getByRole('combobox', { name: 'Theme' })).toHaveValue('system')
  await expect(settings.getByRole('spinbutton', { name: 'Concurrent checks' })).toHaveValue('6')
  await expect(settings.locator('.sv-settings__box--danger')).toHaveCSS('border-top-color', 'rgb(218, 30, 40)')
  await noOverflow('settings 1440')
  await checkA11y(page, 'Settings, General', 'main')
  await shot(page, 'settings-1440')

  const cacheField = settings.getByRole('textbox', { name: 'Cache directory' })
  await cacheField.fill('/srv/sourceverifier/cache')
  await settings.getByRole('button', { name: 'Save the cache directory' }).click()
  await expect(settings.getByText('Cache directory saved.')).toBeVisible()
  // The field saves and the settings store then stores the accepted value.
  if (state.calls.saveCache < 1) throw new Error('The cache directory was not saved')
  await settings.getByRole('button', { name: 'Preview report' }).click()
  await expect(settings.getByLabel('Diagnostic report')).toBeVisible()
  await checkA11y(page, 'Settings, diagnostics preview', 'main')
  await shot(page, 'settings-1440-diagnostics')
  await settings.getByRole('button', { name: 'Preview report' }).click()
  await settings.getByRole('button', { name: 'Clear cached files' }).click()
  const clearDialog = page.getByRole('dialog', { name: 'Clear cached files' })
  await expect(clearDialog.getByText(/the reference library and downloaded papers/)).toBeVisible()
  // A modal dialog is centred in the viewport.
  const box = await clearDialog.boundingBox()
  expect(Math.abs(box.x + box.width / 2 - 720)).toBeLessThan(2)
  expect(Math.abs(box.y + box.height / 2 - 450)).toBeLessThan(2)
  await checkA11y(page, 'Clear cached files dialog', '.sv-dialog')
  await shot(page, 'settings-1440-clear-dialog')
  await page.keyboard.press('Escape')
  await expect(clearDialog).toHaveCount(0)
  await expect(settings).toBeVisible()
  if (state.calls.clearCache !== 0) throw new Error('Cancel must not clear the cache')

  for (const [name, file] of [['Language models', 'language-models'], ['API keys', 'api-keys'], ['Accounts & teams', 'accounts']]) {
    await settingsNav.getByRole('button', { name }).click()
    await expect(settings.getByRole('region', { name })).toBeVisible()
    await noOverflow('settings ' + name)
    await checkA11y(page, 'Settings, ' + name, 'main')
    await shot(page, 'settings-1440-' + file)
  }
  await settingsNav.getByRole('button', { name: 'General' }).click()
  await phone()
  await expect(settings.getByRole('heading', { level: 3, name: 'Theme' })).toBeVisible()
  await noOverflow('settings 390')
  await checkA11y(page, 'Settings 390', 'main')
  await shot(page, 'settings-390')
  await desktop()
  await rail.getByRole('button', { name: 'Settings' }).click()
  await expect(settings).toHaveCount(0)
  await expect(page.getByRole('heading', { level: 1, name: 'Check a document' })).toBeVisible()
  // The close control returns to the view below and to the button that opened the page.
  await rail.getByRole('button', { name: 'Settings' }).focus()
  await page.keyboard.press('Enter')
  await settings.getByRole('button', { name: 'Close settings' }).click()
  await expect(settings).toHaveCount(0)
  await expect(rail.getByRole('button', { name: 'Settings' })).toBeFocused()
  console.log('Production Settings: page, navigation, General rows, path save, diagnostics preview, clear dialog, other sections, 390 px passed')

  // ---- Statistics --------------------------------------------------------
  const statisticsButton = page.getByRole('button', { name: 'Statistics', exact: true })
  await statisticsButton.click()
  const statistics = page.getByRole('main', { name: 'Statistics' })
  await expect(statistics.getByRole('heading', { level: 1, name: 'Statistics' })).toBeFocused()
  await expect(statistics.getByText('How SourceVerifier is used on this server.')).toBeVisible()
  await expect(statisticsButton).toHaveAttribute('aria-current', 'page')
  await expect(sections.locator('[aria-current="page"]')).toHaveCount(0)
  const range = statistics.getByRole('group', { name: 'Time window' })
  await expect(range.getByRole('button')).toHaveText(['7 days', '30 days', '90 days', 'All time'])
  await expect(range.getByRole('button', { name: '30 days' })).toHaveAttribute('aria-pressed', 'true')
  await expect(statistics.locator('.sv-stats__tile-label')).toHaveText(['Users', 'Checks', 'References', 'Verified', 'Errors', 'Warnings', 'Avg duration'])
  await expect(statistics.locator('.sv-stats__tile-value')).toHaveText(['31', '318', '11,204', '9,860', '412', '655', '2:40'])
  await expect(statistics.locator('.sv-stats__tile-sub')).toHaveText(['42 registered', '291 distinct papers', '35 per check', '88.0%',
    '3.7 per 100 references', '5.8 per 100 references', 'minutes per check'])
  await expect(statistics.locator('.sv-stats__tile-value').first()).toHaveCSS('font-weight', '300')
  await expect(statistics.getByRole('img', { name: 'Checks per day' }).locator('path')).toHaveCount(30)
  await expect(statistics.getByRole('img', { name: 'Checks per day' }).locator('text')).toHaveText(['Nov 11', 'Nov 26', 'Dec 10'])
  await expect(statistics.getByText('Highest day: 19 checks (Dec 9)')).toBeVisible()
  await expect(statistics.getByRole('heading', { level: 3 })).toHaveText(['Checks per day, last 30 days', 'Source of the document',
    'How references were extracted', 'Models used', 'Why checks failed'])
  await expect(statistics.locator('.sv-stats__share').first()).toHaveText('Uploaded file71%')
  await noOverflow('statistics 1440')
  await checkA11y(page, 'Statistics', 'main')
  await shot(page, 'statistics-1440')
  await statistics.getByRole('button', { name: 'Users' }).click()
  await expect(statistics.getByText('Ada Lovelace')).toBeVisible()
  await checkA11y(page, 'Statistics, users', 'main')
  await shot(page, 'statistics-1440-users')
  await statistics.getByRole('button', { name: 'Papers' }).click()
  await expect(statistics.getByText('Attention is all you need')).toBeVisible()
  await checkA11y(page, 'Statistics, papers', 'main')
  await shot(page, 'statistics-1440-papers')
  await statistics.getByRole('button', { name: 'Overview' }).click()
  await phone()
  await expect(statistics.locator('.sv-stats__tile').first()).toBeVisible()
  await noOverflow('statistics 390')
  await checkA11y(page, 'Statistics 390', 'main')
  await shot(page, 'statistics-390')
  await desktop()
  state.statistics = 'empty'
  await range.getByRole('button', { name: '7 days' }).click()
  await expect(statistics.getByText('No activity in this window.')).toBeVisible()
  await expect(statistics.getByText('No data in this window.')).toHaveCount(4)
  await checkA11y(page, 'Statistics, no data', 'main')
  await shot(page, 'statistics-1440-no-data')
  state.statistics = 'error'
  await range.getByRole('button', { name: '90 days' }).click()
  await expect(statistics.getByRole('alert')).toHaveText('Admin access required')
  await checkA11y(page, 'Statistics, error', 'main')
  await shot(page, 'statistics-1440-error')
  state.statistics = 'full'
  await statistics.getByRole('button', { name: 'Close statistics' }).click()
  await expect(statistics).toHaveCount(0)
  await expect(page.getByRole('heading', { level: 1, name: 'Check a document' })).toBeVisible()
  await sections.getByRole('button', { name: 'My folders' }).click()
  console.log('Production Statistics: tiles, chart, breakdowns, range, users and papers, no data, error, 390 px passed')

  // ---- My folders --------------------------------------------------------
  const folders = page.getByRole('main', { name: 'My folders' })
  await expect(folders.getByRole('heading', { level: 1, name: 'My folders' })).toBeFocused()
  await expect(folders.getByText('3 folders')).toBeVisible()
  await expect(folders.locator('.sv-legend')).toHaveText('Each square is one reference:VerifiedCorrectedWarningErrorUnverified')
  const seminar = folders.getByRole('button', { name: 'Seminar Medienpädagogik' })
  await expect(seminar).toHaveAttribute('aria-expanded', 'false')
  await seminar.focus()
  await page.keyboard.press('Enter')
  await expect(seminar).toHaveAttribute('aria-expanded', 'true')
  const documents = folders.getByRole('list', { name: 'Folder checks' })
  await expect(documents.getByRole('listitem')).toHaveCount(6)
  await expect(documents.locator('.sv-folder-doc__open')).toHaveText(['Hausarbeit_Schmidt_Medienkompetenz.pdf', 'Hausarbeit_Yilmaz_Lernplattformen.docx',
    'Hausarbeit_Keller_Gamification.pdf', 'Hausarbeit_Novak_Podcasts.pdf', 'Hausarbeit_Braun_KI_Feedback.docx', 'Hausarbeit_Aydin_Erklaervideos.pdf'])
  await expect(documents.getByText('34 references')).toBeVisible()
  await expect(documents.getByText('All good.')).toHaveCount(2)
  const openRow = folders.locator('.sv-folder--open .sv-folder__row')
  await expect(openRow.locator('.sv-square')).toHaveCount(181)
  await expect(openRow.getByText('4 questions for you.')).toBeVisible()
  await expect(openRow.getByText(/^in 3 of 6 documents · 8 unverified/)).toBeVisible()
  await expect(folders.locator('.sv-folder__documents')).toHaveCSS('background-color', 'rgb(250, 250, 250)')
  await expect(documents.locator('.sv-square').first()).toHaveCSS('width', '6px')
  await noOverflow('folders 1440')
  await checkA11y(page, 'My folders, open folder', 'main')
  await shot(page, 'folders-1440')
  await folders.getByRole('button', { name: 'New folder' }).click()
  const folderDialog = page.getByRole('dialog', { name: 'New folder' })
  await expect(folderDialog.getByLabel('Folder name')).toBeFocused()
  await checkA11y(page, 'New folder dialog', '.sv-dialog')
  await shot(page, 'folders-1440-new-folder')
  await page.keyboard.press('Escape')
  await expect(folders.getByRole('button', { name: 'New folder' })).toBeFocused()
  await phone()
  await expect(documents.getByRole('listitem').first()).toBeVisible()
  await noOverflow('folders 390')
  await checkA11y(page, 'My folders 390', 'main')
  await shot(page, 'folders-390')
  await folders.evaluate(element => element.scrollTo(0, 360))
  await shot(page, 'folders-390-documents')

  state.folders = 'empty'
  await drawerTo('Recent checks')
  await drawerTo('My folders')
  await expect(folders.getByRole('heading', { level: 3, name: 'No folders yet' })).toBeVisible()
  await expect(folders.getByRole('button', { name: 'New folder' })).toHaveCount(1)
  await noOverflow('folders empty 390')
  await shot(page, 'folders-390-empty')
  await desktop()
  await checkA11y(page, 'My folders, empty', 'main')
  await shot(page, 'folders-1440-empty')
  state.folders = 'full'
  console.log('Production My folders: h2 title, legend, keyboard open, documents sorted with squares, dialog focus, empty state, 390 px passed')

  // ---- Dark theme (not drawn; the tokens map to Carbon g100 roles) ---------
  await page.emulateMedia({ colorScheme: 'dark' })
  await sections.getByRole('button', { name: 'Reference library' }).click()
  await expect(table.locator('.sv-library__row')).toHaveCount(9)
  await checkA11y(page, 'Reference library, dark', 'main')
  await shot(page, 'library-1440-dark')
  await statisticsButton.click()
  await expect(statistics.locator('.sv-stats__tile')).toHaveCount(7)
  await checkA11y(page, 'Statistics, dark', 'main')
  await shot(page, 'statistics-1440-dark')
  for (const [name, proof] of [['Users', 'Ada Lovelace'], ['Papers', 'Attention is all you need']]) {
    await statistics.getByRole('button', { name }).click()
    await expect(statistics.getByText(proof)).toBeVisible()
    await checkA11y(page, 'Statistics, ' + name.toLowerCase() + ', dark', 'main')
  }
  await rail.getByRole('button', { name: 'Settings' }).click()
  await expect(settings.getByRole('heading', { level: 3, name: 'Theme' })).toBeVisible()
  await checkA11y(page, 'Settings, dark', 'main')
  await shot(page, 'settings-1440-dark')
  for (const name of ['Language models', 'API keys', 'Accounts & teams']) {
    await settingsNav.getByRole('button', { name }).click()
    await expect(settings.getByRole('region', { name })).toBeVisible()
    await checkA11y(page, 'Settings, ' + name + ', dark', 'main')
  }
  await shot(page, 'settings-1440-accounts-dark')
  await settingsNav.getByRole('button', { name: 'General' }).click()
  await sections.getByRole('button', { name: 'My folders' }).click()
  await folders.getByRole('button', { name: 'Seminar Medienpädagogik' }).click()
  await expect(documents.getByRole('listitem')).toHaveCount(6)
  await checkA11y(page, 'My folders, dark', 'main')
  await shot(page, 'folders-1440-dark')
  await page.emulateMedia({ colorScheme: 'light' })
  console.log('Production Area 4 dark theme: library, statistics, settings and folders passed')
}
