// Area 3 production smoke: check detail page, reference card states, legend
// filter, remove + undo, list tabs, share dialog, Chat & summarize, the running
// state and the 390 px layout. Called from verify-carbon-shell.mjs.
import { detailCheck, detailReferences, runningCheck } from './detail-fixture.mjs'

export async function verifyDetail(page, { expect, checkA11y, shot }) {
  let results = detailReferences()
  let lists = [{ id: 'further_checks', name: 'Further checks' }, { id: 'could_not_find', name: 'Could not find' }]
  const calls = { remove: 0, restore: 0, library: 0, search: 0, chat: 0, list: 0, summary: 0 }
  const removed = new Map()
  const matchOperation = { operation_id: 'search-match', check_id: 40, reference_key: 'uid:r12', operation_type: 'search-all' }
  const check = () => ({
    ...detailCheck(results), processed_refs: results.length, reference_lists: lists, removed_references: [...removed.values()],
  })
  const handler = async (route) => {
    const request = route.request()
    const path = decodeURIComponent(new URL(request.url()).pathname)
    const method = request.method()
    if (path === '/api/history') return route.fulfill({ json: [check(), runningCheck()] })
    if (path === '/api/history/40') return route.fulfill({ json: check() })
    if (path === '/api/history/41') return route.fulfill({ json: runningCheck() })
    if (/^\/api\/history\/4[01]\/reextract-errors$/.test(path)) return route.fulfill({ json: { operations: [] } })
    if (/^\/api\/history\/40\/references\/uid:r[45]$/.test(path) && method === 'DELETE') {
      calls.remove += 1
      const uid = path.split('uid:')[1]
      const index = results.findIndex(item => item.ref_uid === uid)
      if (index === -1) return route.fulfill({ status: 404 })
      const reference = results[index]
      // This fixture's original bibliography has consecutive printed numbers.
      const snapshot = { reference, position: reference.entry_number - 1 }
      removed.set(uid, snapshot)
      results = results.filter((_, position) => position !== index)
      return route.fulfill({ json: { removed: true, total_refs: results.length, removed_reference: snapshot } })
    }
    if (/^\/api\/history\/40\/references\/uid:r[45]\/restore$/.test(path) && method === 'POST') {
      calls.restore += 1
      expect(request.postData()).toBeNull()
      const uid = path.split('uid:')[1].split('/')[0]
      const snapshot = removed.get(uid)
      if (!snapshot) return route.fulfill({ status: 404 })
      removed.delete(uid)
      const { reference } = snapshot
      const position = snapshot.position - [...removed.values()].filter(item => item.position < snapshot.position).length
      results = [...results.slice(0, position), reference, ...results.slice(position)]
      return route.fulfill({ json: { reference, position, total_refs: results.length } })
    }
    if (path.startsWith('/api/history/40/references/') && path.endsWith('/verify-async')) {
      return route.fulfill({ json: { operation_id: 'verify-' + Date.now(), check_id: 40, reference_key: 'uid:r4', operation_type: 'verify', status: 'queued' } })
    }
    if (path === '/api/history/40/references/uid:r4/search-all') {
      calls.search += 1
      const sources = Object.fromEntries(Array.from({ length: 15 }, (_, i) => ['db' + i, { database: 'db' + i, status: 'no_match' }]))
      return route.fulfill({ json: { operation_id: 'search-1', check_id: 40, reference_key: 'uid:r4', operation_type: 'search-all',
        status: 'completed', reference: results.find((ref) => ref.ref_uid === 'r4'), sources } })
    }
    if (path === '/api/history/40/references/uid:r12/search-all') {
      calls.search += 1
      return route.fulfill({ json: { ...matchOperation, status: 'queued' } })
    }
    if (path === '/api/reference-searches/search-match') {
      const target = results.find(ref => ref.ref_uid === 'r12')
      const reference = { ...target, status: 'verified', errors: [], warnings: [], matched_database: 'OpenAlex' }
      results = results.map(ref => ref.ref_uid === 'r12' ? reference : ref)
      return route.fulfill({ json: { ...matchOperation, status: 'completed', reference, progress: {
        operation_type: 'search-all', sequence: 2, sources: { openalex: { database: 'openalex', status: 'matched' } },
      } } })
    }
    if (path === '/api/check/40/summarize') {
      calls.summary += 1
      return route.fulfill({ json: { source: 'pdf', summary: 'A paper about reliable referencing.' } })
    }
    if (path === '/api/history/40/reference-lists' && method === 'POST') {
      calls.list += 1
      const list = { id: 'look', name: request.postDataJSON().name }
      lists = [...lists, list]
      return route.fulfill({ json: { list, lists, references: [] } })
    }
    if (path === '/api/check/40/chat') {
      calls.chat += 1
      return route.fulfill({ json: { source: 'pdf', answer: 'Two: [4], where M. Becker and G. Hagel are not on the published record, and [17], where two records match closely.' } })
    }
    if (path === '/api/references/seen/remove') {
      calls.library += 1
      return route.fulfill({ json: { removed: request.postDataJSON().reference.ref_uid === 'r4' } })
    }
    return route.fallback()
  }
  await page.route('**/api/**', handler)

  // ---- detail page, base frame ------------------------------------------
  await page.emulateMedia({ colorScheme: 'light' })
  await page.setViewportSize({ width: 1440, height: 1000 })
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click()
  await page.reload()
  const recent = page.getByRole('region', { name: 'Recent checks' })
  await recent.getByRole('button', { name: 'A Systematic Mapping Study of Reliable Referencing', exact: true }).click()
  const main = page.getByRole('main', { name: 'SourceVerifier check workspace' })
  await expect(main.getByRole('heading', { level: 2, name: 'ICDTE_DE5031_Bigler_chatti.docx' })).toBeVisible()
  await expect(page.locator('h1')).toHaveCount(1)
  await expect(main.getByText('36 references: 31 verified, 1 corrected, 2 warnings, 1 error, 1 unverified')).toBeVisible()
  const tabs = main.getByRole('tablist', { name: 'Check views' })
  await expect(tabs.getByRole('tab')).toHaveText(['References', 'Chat & summarize', 'Further checks3', 'Could not find0'])
  await expect(tabs.getByRole('tab', { name: 'References' })).toHaveAttribute('aria-selected', 'true')
  await expect(main.getByRole('button', { name: 'Re-check open references (2)' })).toBeVisible()
  const side = main.getByRole('complementary', { name: 'References overview' })
  await expect(side.getByText('All 36 references')).toBeVisible()
  await expect(side.getByRole('list', { name: 'References by status', exact: true }).getByRole('listitem')).toHaveCount(36)
  const paper = main.getByRole('region', { name: 'Document' })
  const entryNumbers = paper.locator('.sv-entry__number')
  const expectedNumbers = results.map(ref => `[${ref.entry_number}]`)
  await expect(entryNumbers).toHaveText(expectedNumbers)
  await expect(paper.getByRole('button', { name: /more references/ })).toHaveCount(0)
  // Opening a saved check shows [1] with its card and its context marked yellow, without taking focus.
  const firstTitle = 'Reference title number 1 about citation verification'
  await expect(main.getByRole('article', { name: firstTitle })).toBeVisible()
  await expect(paper.getByRole('button', { name: /^\[1\] / })).toHaveAttribute('aria-pressed', 'true')
  await expect(main.locator('.sv-canvas__aside').getByRole('list', { name: 'In-text citations of reference 1' }).locator('.sv-paper__context-selected'))
    .toHaveCSS('background-color', 'rgb(253, 220, 105)')
  expect(await page.evaluate(() => !!document.activeElement?.closest('.sv-card, .sv-paper, .sv-side, .sv-detail-slot'))).toBe(false)
  await checkA11y(page, 'Check detail opened on [1]', '.sv-detail')
  await paper.getByRole('button', { name: /^\[4\] / }).click()
  const card = main.getByRole('article', { name: /^Retrieved & Included Papers/ })
  await expect(card.getByText('Reference [4] · Used 2× in this paper', { exact: true })).toBeVisible()
  await expect(card.getByText('Author list needs confirmation.')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Keep original' })).toBeVisible()
  await expect(card.getByRole('button', { name: 'Deep search' })).toBeVisible()
  // Citing passages sit open directly above the card; the card has no second disclosure.
  const passages = main.getByRole('list', { name: 'In-text citations of reference 4' })
  const complete = card.getByRole('button', { name: 'Show complete suggestion' })
  await expect(card.getByRole('button', { name: /citing passage/ })).toHaveCount(0)
  await expect(passages.locator('xpath=ancestor::div[contains(@class, "sv-detail-slot")]/article')).toHaveCount(1)
  await expect(complete).toHaveCSS('line-height', '18px')
  await expect(complete.locator('svg')).toHaveCount(1)
  for (const name of ['Apply', 'Keep original', 'Deep search']) {
    const label = card.getByRole('button', { name, exact: true }).locator('.sv-dbtn__label')
    expect(await label.evaluate(node => node.scrollWidth <= node.clientWidth), name + ' label fits').toBe(true)
  }
  await expect(passages.getByText('Section 3.2 · page 4')).toBeVisible()
  await card.getByRole('button', { name: 'Show 4 links' }).click()
  await card.getByRole('button', { name: /Show complete/ }).click()
  await expect(paper.getByRole('button', { name: 'Remove reference' })).toBeVisible()
  await checkA11y(page, 'Check detail', '.sv-detail')
  await shot(page, 'detail-1440')
  await main.evaluate((element) => element.scrollTo(0, 0))
  console.log('Production detail: title bar, tabs, paper, side panel and the expanded warning card passed')

  // ---- deep search, then the other card states ---------------------------
  await card.getByRole('button', { name: 'Deep search' }).click()
  const deep = card.getByRole('region', { name: 'Deep search' })
  await expect(deep.getByText('Deep search finished')).toBeVisible()
  await expect(deep.getByText('15 databases searched, no better match found.')).toBeVisible()
  await expect(deep.getByRole('button', { name: 'Suggest alternative' })).toBeVisible()
  if (calls.search !== 1) throw new Error('Expected one deep search request, got ' + calls.search)
  await checkA11y(page, 'Card deep search', '.sv-card')
  await shot(page, 'detail-1440-card-deep-search')
  const unverifiedEntry = paper.getByRole('button', { name: /^\[21\] / })
  await expect(unverifiedEntry).toHaveAttribute('aria-pressed', 'false')
  // Light theme: --sv-text-secondary #525252 on --sv-bg #f4f4f4 behind a 4px dashed edge.
  await expect(unverifiedEntry).toHaveCSS('color', 'rgb(82, 82, 82)')
  await expect(unverifiedEntry).toHaveCSS('background-color', 'rgb(244, 244, 244)')
  await expect(unverifiedEntry).toHaveCSS('border-left-style', 'dashed')
  await expect(unverifiedEntry).toHaveCSS('border-left-width', '4px')
  await unverifiedEntry.hover()
  await expect(unverifiedEntry.locator('.sv-entry__body')).toHaveCSS('text-decoration-line', 'underline')
  await expect(unverifiedEntry).toHaveCSS('color', 'rgb(82, 82, 82)')
  for (const [number, name, text] of [[12, 'error', 'Year doesn’t match the published record.'], [21, 'unverified', 'Could not verify.'],
    [18, 'verified', 'Matches the published record.'], [34, 'corrected', 'Corrected by you.']]) {
    await side.getByRole('button', { name: new RegExp('^Reference ' + number + ':') }).click()
    const stateCard = main.locator('.sv-card')
    await expect(stateCard).toHaveClass(new RegExp('sv-card--' + name))
    await expect(stateCard.getByText(text)).toBeVisible()
    if (name === 'unverified') {
      await expect(unverifiedEntry).toHaveAttribute('aria-pressed', 'true')
      await expect(unverifiedEntry).toHaveCSS('color', 'rgb(38, 38, 38)')
      await expect(stateCard.getByRole('button', { name: 'Apply' })).toHaveCount(0)
      await expect(stateCard.getByRole('button', { name: 'About this paper' })).toHaveCount(0)
    }
    if (name === 'corrected') await expect(stateCard.getByRole('button', { name: 'Undo correction' })).toBeVisible()
    if (name === 'verified') await expect(stateCard.getByRole('button', { name: 'Keep original' })).toHaveCount(0)
    await checkA11y(page, 'Card ' + name, '.sv-card')
    await shot(page, 'detail-1440-card-' + name)
  }
  await expect(paper.locator('.sv-entry.is-selected del')).toContainText('ICT for Intelligent Systems')
  await expect(paper.locator('.sv-entry.is-selected ins')).toContainText('Smart Innovation')
  await side.getByRole('button', { name: /^Reference 4:/ }).click()
  await card.getByRole('button', { name: 'About this paper' }).click()
  const sheet = main.getByRole('dialog', { name: /^Retrieved & Included Papers/ })
  await expect(sheet.getByText('Chat about this reference')).toBeVisible()
  await expect(sheet.getByText(/1,204 retrieved records/)).toBeVisible()
  await checkA11y(page, 'Additional information', '.sv-detail')
  await shot(page, 'detail-1440-info-sheet')
  await sheet.getByRole('button', { name: 'Close additional information' }).click()
  console.log('Production detail: deep search result, error / unverified / verified / corrected cards and the info sheet passed')

  // ---- legend filter -----------------------------------------------------
  await side.getByRole('button', { name: /^Warning/ }).click()
  await expect(paper.getByText('Showing 2 of 36 references')).toBeVisible()
  await expect(paper.locator('.sv-entry')).toHaveCount(2)
  await expect(side.getByRole('button', { name: /^Warning/ })).toHaveAttribute('aria-pressed', 'true')
  await expect(side.getByRole('button', { name: /^Reference 5:/ })).toBeDisabled()
  await checkA11y(page, 'Legend filter', '.sv-detail')
  await shot(page, 'detail-1440-filter')
  await paper.getByRole('button', { name: 'Clear the Warning filter' }).click()
  await expect(paper.getByText('Showing 2 of 36 references')).toHaveCount(0)
  console.log('Production detail: legend filter, filter chip and Show all passed')

  // ---- remove + undo -----------------------------------------------------
  await expect(paper.getByRole('button', { name: /^\[4\] / })).toHaveAttribute('aria-pressed', 'true')
  await paper.getByRole('button', { name: 'Remove reference' }).click()
  const confirm = page.getByRole('dialog', { name: 'Remove reference [4]?' })
  await expect(confirm.getByText(/not changed/)).toBeVisible()
  await checkA11y(page, 'Remove confirmation', '.sv-detail')
  await shot(page, 'detail-1440-remove-confirm')
  await confirm.getByRole('button', { name: 'Remove' }).click()
  const toast = page.getByRole('status').filter({ hasText: 'Reference [4] removed from this check and from your library.' })
  await expect(toast).toBeVisible()
  await expect(side.getByText('35 references · 1 removed')).toBeVisible()
  await expect(side.getByRole('img', { name: `Reference 4: ${removed.get('r4').reference.title} — removed`, exact: true })).toBeVisible()
  // A removed reference is never the default excerpt: it moves to the first located reference.
  const removedSentence = 'The retrieved and included papers are published as a dataset'
  await expect(paper.getByText(removedSentence, { exact: false })).toHaveCount(0)
  await expect(paper.getByRole('list', { name: 'In-text citations of reference 1' })).toBeVisible()
  await expect(paper.getByRole('button', { name: 'Open reference 4' })).toHaveCount(0)
  await expect(main.getByText(/35 references: .* · 1 removed/)).toBeVisible()
  await checkA11y(page, 'Removed + undo toast', '.sv-detail')
  await shot(page, 'detail-1440-remove-undo')
  await side.getByRole('button', { name: /^Reference 5:/ }).click()
  await paper.getByRole('button', { name: 'Remove reference' }).click()
  await page.getByRole('dialog', { name: 'Remove reference [5]?' }).getByRole('button', { name: 'Remove' }).click()
  const nextToast = page.getByRole('status').filter({ hasText: 'Reference [5] removed from this check.' })
  await expect(nextToast).toBeVisible()
  await expect(toast).toHaveCount(0)
  await expect(side.getByText('34 references · 2 removed')).toBeVisible()
  await nextToast.getByRole('button', { name: 'Undo' }).click()
  await expect(side.getByRole('button', { name: /^Reference 5: Linking References/ })).toBeVisible()
  await expect(side.getByText('35 references · 1 removed')).toBeVisible()
  await side.getByText('Removed references (1)').click()
  await checkA11y(page, 'Removed references disclosure', '.sv-detail')
  // Still reachable: the disclosure shows the removed reference's citations, grey and without links.
  await expect(paper.getByText(removedSentence, { exact: false })).toHaveCount(0)
  await side.getByRole('button', { name: 'Show reference [4] in document' }).click()
  await expect(side.getByRole('button', { name: 'Show reference [4] in document' })).toHaveAttribute('aria-pressed', 'true')
  const removedExcerpt = paper.getByRole('list', { name: 'In-text citations of removed reference 4' })
  await expect(removedExcerpt.getByText(removedSentence, { exact: false })).toBeVisible()
  await expect(removedExcerpt.getByRole('listitem')).toHaveCount(2)
  await expect(removedExcerpt.locator('.sv-chip--removed')).toHaveCount(2)
  await expect(removedExcerpt.locator('.sv-chip--removed').first()).toHaveText('[4]')
  await expect(removedExcerpt.getByRole('listitem').first()).toHaveCSS('color', 'rgb(82, 82, 82)')
  await expect(paper.getByRole('button', { name: 'Open reference 4' })).toHaveCount(0)
  await expect(removedExcerpt.getByRole('button')).toHaveCount(0)
  await checkA11y(page, 'Removed reference excerpt', '.sv-detail')
  await shot(page, 'detail-1440-removed-excerpt')
  await side.getByRole('button', { name: 'Restore reference [4]' }).click()
  await expect(side.getByRole('button', { name: /^Reference 4: Retrieved/ })).toBeVisible()
  await expect(side.getByText('All 36 references')).toBeVisible()
  await expect(paper.getByRole('list', { name: 'In-text citations of removed reference 4' })).toHaveCount(0)
  await expect(paper.getByText(removedSentence, { exact: false })).toHaveCount(0)
  if (calls.remove !== 2 || calls.restore !== 2 || calls.library !== 2) throw new Error('Unexpected remove/restore calls: ' + JSON.stringify(calls))
  console.log('Production detail: two removals, accurate library notices, Undo and per-reference restore passed')

  // ---- list tab + new list -----------------------------------------------
  await tabs.getByRole('tab', { name: /^Further checks/ }).click()
  await expect(paper.getByText(/· 3 of 36 references/)).toBeVisible()
  await expect(side.getByRole('status')).toHaveText('3 of 36 available references are in this list')
  await expect(paper.locator('.sv-entry')).toHaveCount(3)
  await side.getByRole('button', { name: /^Reference 4:/ }).click()
  await expect(card.getByRole('button', { name: 'Save to list' })).toHaveCSS('background-color', 'rgb(237, 240, 248)')
  await checkA11y(page, 'List tab', '.sv-detail')
  await shot(page, 'detail-1440-lists')
  await main.getByRole('button', { name: 'New list' }).click()
  const newList = page.getByRole('dialog', { name: 'New list' })
  await expect(newList.getByLabel('List name')).toBeFocused()
  await newList.getByLabel('List name').fill('Look up myself')
  await checkA11y(page, 'New list popover', '.sv-detail')
  await shot(page, 'detail-1440-new-list')
  await newList.getByRole('button', { name: 'Create list' }).click()
  await expect(tabs.getByRole('tab', { name: /^Look up myself/ })).toHaveAttribute('aria-selected', 'true')
  if (calls.list !== 1) throw new Error('Expected one list request, got ' + calls.list)
  console.log('Production detail: list tab, list bar, dimmed grid and New list popover passed')

  // ---- share dialog -------------------------------------------------------
  await tabs.getByRole('tab', { name: 'References' }).click()
  await main.getByRole('button', { name: 'Share results' }).click()
  const share = page.getByRole('dialog', { name: 'Share results' })
  await expect(share.getByText('36 references', { exact: true })).toBeVisible()
  await expect(share.getByText('1 corrected', { exact: true })).toBeVisible()
  await expect(share.getByText('2 warnings', { exact: true })).toBeVisible()
  const box = await share.boundingBox()
  const viewport = page.viewportSize()
  expect(Math.abs(box.x + box.width / 2 - viewport.width / 2)).toBeLessThan(2)
  expect(Math.abs(box.y + box.height / 2 - viewport.height / 2)).toBeLessThan(2)
  await expect(share.getByRole('checkbox', { name: 'Full reference list' })).toBeChecked()
  await expect(share.getByRole('button', { name: 'Download HTML' })).toBeEnabled()
  await share.getByRole('button', { name: 'PDF' }).click()
  await expect(share.getByRole('button', { name: 'Download PDF' })).toBeVisible()
  await share.getByRole('button', { name: 'HTML' }).click()
  await checkA11y(page, 'Share dialog', '.sv-share')
  await shot(page, 'detail-1440-share')
  await page.keyboard.press('Escape')
  await expect(share).toHaveCount(0)
  console.log('Production detail: share dialog formats, include options and Escape passed')

  // ---- Chat & summarize -----------------------------------------------------
  await tabs.getByRole('tab', { name: 'Chat & summarize' }).click()
  await expect(main.getByRole('heading', { name: 'Summary of this check' })).toBeVisible()
  await main.getByRole('button', { name: 'Summarize the paper', exact: true }).filter({ has: page.locator('.sv-dbtn__label') }).click()
  await expect(main.getByText('A paper about reliable referencing.')).toBeVisible()
  expect(calls.summary).toBe(1)
  await main.getByRole('button', { name: 'Which references need my attention?' }).click()
  await expect(main.getByText(/where two records match closely/)).toBeVisible()
  if (calls.chat !== 1) throw new Error('Expected one chat request, got ' + calls.chat)
  await checkA11y(page, 'Chat & summarize', '.sv-detail')
  await shot(page, 'detail-1440-chat')
  console.log('Production detail: Chat & summarize summary and chat passed')

  // ---- a search in progress, then a persisted verified match -------------------
  await tabs.getByRole('tab', { name: 'References' }).click()
  await side.getByRole('button', { name: /^Reference 12:/ }).click()
  const errorCard = main.getByRole('article', { name: /^Fabrication and errors/ })
  await errorCard.getByRole('button', { name: 'Deep search' }).click()
  const result = errorCard.getByRole('region', { name: 'Deep search' })
  await expect(result.getByText('Deep search running')).toBeVisible()
  await shot(page, 'detail-1440-card-deep-search-running')
  // The real search manager reconciles the saved operation when coming online.
  await page.evaluate(() => window.dispatchEvent(new Event('online')))
  await expect(result.getByText('Deep search found a verified match')).toBeVisible()
  await expect(result.getByText(/^Found in OpenAlex/)).toBeVisible()
  await expect(side.getByRole('button', { name: /^Reference 12: .* — Verified$/ })).toBeVisible()
  expect(calls.search).toBe(2)
  await checkA11y(page, 'Deep-search match', '.sv-card')
  await shot(page, 'detail-1440-card-deep-search-match')
  await result.getByRole('button', { name: 'Done' }).click()
  await expect(result).toHaveCount(0)

  // ---- check still running ---------------------------------------------------
  await main.getByRole('button', { name: 'Recent checks' }).click()
  await recent.getByRole('button', { name: 'In-progress mapping study', exact: true }).click()
  await expect(main.getByRole('status').filter({ hasText: /Checking reference 22 of 36/ })).toBeVisible()
  await expect(main.getByRole('progressbar', { name: 'Check progress' })).toHaveAttribute('aria-valuenow', '58')
  await expect(main.getByRole('button', { name: 'Cancel check' })).toBeEnabled()
  await expect(main.getByRole('button', { name: 'Share results' })).toBeDisabled()
  await expect(main.getByText('References 22 to 36 are still being checked')).toBeVisible()
  await expect(main.locator('.sv-card')).toHaveCount(0)
  // Without a selection the excerpt shows the margin-note reference ([4]) with its chip emphasized.
  await expect(paper.getByRole('list', { name: 'In-text citations of reference 4' })).toBeVisible()
  await expect(paper.getByRole('button', { name: 'Open reference 4' }).first()).toHaveCSS('border-top-width', '2px')
  await expect(paper.getByRole('button', { name: 'Open reference 17' })).toHaveCount(0)
  await expect(main.locator('.sv-canvas')).toHaveCSS('background-color', 'rgb(232, 232, 232)')
  await expect(side.getByRole('button', { name: /^Not checked yet/ })).toBeVisible()
  await checkA11y(page, 'Running check', '.sv-detail')
  await shot(page, 'detail-1440-running')
  // Selecting another reference replaces the margin-note default; its citing passages move above its card.
  await side.getByRole('button', { name: /^Reference 17:/ }).click()
  await expect(main.locator('.sv-canvas__aside').getByRole('list', { name: 'In-text citations of reference 17' })).toBeVisible()
  await expect(paper.locator('.sv-paper__body')).toHaveCount(0)
  await expect(paper.getByRole('button', { name: 'Open reference 4' })).toHaveCount(0)
  const showMore = paper.getByRole('button', { name: /^Show 7 more references; go to Reference 6$/ })
  await expect(showMore).toBeVisible()
  await expect(showMore).toHaveText('Show 7 more references')
  await expect(paper.getByRole('button', { name: /^\[6\] / })).toHaveCount(0)
  await showMore.focus()
  await page.keyboard.press('Enter')
  await expect(entryNumbers).toHaveText(expectedNumbers)
  await expect(paper.getByRole('button', { name: /^\[6\] / })).toBeFocused()
  console.log('Production detail: running check progress, Cancel check, still-checking row and not-checked squares passed')

  // ---- 390 px -----------------------------------------------------------------
  await main.getByRole('button', { name: 'Recent checks' }).click()
  await page.setViewportSize({ width: 390, height: 844 })
  await recent.getByRole('button', { name: 'A Systematic Mapping Study of Reliable Referencing', exact: true }).click()
  await expect(main.getByRole('heading', { level: 2, name: 'ICDTE_DE5031_Bigler_chatti.docx' })).toBeVisible()
  // Opened at 390 px, the check shows [1] with its inline card and no horizontal overflow.
  await expect(paper.getByRole('article', { name: firstTitle })).toBeVisible()
  await expect(unverifiedEntry).toHaveCSS('color', 'rgb(82, 82, 82)')
  await expect(paper.locator('.sv-paper__context-selected')).toHaveCSS('background-color', 'rgb(253, 220, 105)')
  const openOverflowX = await page.evaluate(() => [document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ...[...document.querySelectorAll('main, .sv-detail, .sv-title, .sv-paper, .sv-card, .sv-side')].map((el) => el.scrollWidth - el.clientWidth)])
  if (openOverflowX.some((delta) => delta > 0)) throw new Error('Horizontal overflow at 390 px after opening: ' + openOverflowX.join(','))
  await checkA11y(page, 'Check detail 390 opened on [1]', '.sv-detail')
  await paper.getByRole('button', { name: /^\[4\] / }).click()
  await expect(main.getByRole('article', { name: /^Retrieved & Included Papers/ })).toBeVisible()
  const overflowX = await page.evaluate(() => [document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ...[...document.querySelectorAll('main, .sv-detail, .sv-title, .sv-paper, .sv-card, .sv-side')].map((el) => el.scrollWidth - el.clientWidth)])
  if (overflowX.some((delta) => delta > 0)) throw new Error('Horizontal overflow at 390 px: ' + overflowX.join(','))
  const keepLabel = card.getByRole('button', { name: 'Keep original', exact: true }).locator('.sv-dbtn__label')
  expect(await keepLabel.evaluate(node => node.scrollWidth <= node.clientWidth)).toBe(true)
  await checkA11y(page, 'Check detail 390', '.sv-detail')
  await main.evaluate(element => element.scrollTo(0, 0))
  await shot(page, 'detail-390')
  await main.getByRole('article', { name: /^Retrieved & Included Papers/ }).scrollIntoViewIfNeeded()
  await shot(page, 'detail-390-card')
  console.log('Production detail 390 px: stacked title bar, paper, inline card and side panel without horizontal scroll passed')
  await page.unroute('**/api/**', handler)
}
