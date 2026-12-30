import AxeBuilder from '@axe-core/playwright';
import { chromium, expect } from '@playwright/test';
import { verifyDetail } from './verify-detail.mjs';
import { verifyArea4 } from './verify-area4.mjs';

// WCAG 2.1 A/AA scan of the current view; serious or critical findings fail.
async function checkA11y(page, label, include) {
  let builder = new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']);
  if (include) builder = builder.include(include);
  const { violations } = await builder.analyze();
  for (const v of violations) console.log('axe ' + label + ': ' + v.impact + ' ' + v.id + ' (' + v.nodes.length + ') ' + v.nodes.slice(0, 3).map(n => n.target.join(' ')).join(' | '));
  const blocking = violations.filter(v => v.impact === 'serious' || v.impact === 'critical');
  if (process.env.AXE_DETAILS) for (const v of blocking) for (const n of v.nodes) console.log('  ' + v.id + ': ' + n.html.slice(0, 160) + ' :: ' + (n.any[0]?.message || n.failureSummary || '').slice(0, 200));
  if (blocking.length) throw new Error('axe ' + label + ': ' + blocking.map(v => v.id).join(', '));
  console.log('axe ' + label + ': no serious/critical WCAG A/AA violations (' + violations.length + ' minor)');
}

// Optional evidence screenshots; the pause lets theme transitions settle.
const shot = async (page, name) => {
  if (!process.env.SHOT_DIR) return;
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}.png`, timeout: 15_000 });
};

// Exercise the production entry without credentials or a running backend.
const url = new URL(process.argv[2] || 'http://127.0.0.1:4175');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, colorScheme: 'light' });
  const page = await context.newPage();
  page.on('pageerror', (error) => console.error(error));
  const check = { id: 8, paper_title: 'Fixture paper', paper_source: 'Fixture document', status: 'completed', source_type: 'text', timestamp: '2026-01-01T00:00:00Z' };
  let folder = null;
  let filed = false;
  const cited = { ref_uid: 'r1', index: 0, title: 'Attention is all you need', authors: ['A. Vaswani'], year: 2016, status: 'error',
    errors: [{ error_type: 'year', error_details: 'Year mismatch' }], warnings: [],
    cited_metadata: { title: 'Attention is all you need', authors: ['A. Vaswani'], year: 2016 },
    corrected_reference: { year: 2017 }, citation_contexts: [{ sentence: 'Transformers were introduced by Vaswani et al.' }] };
  const repeated = { ref_uid: 'r2', index: 1, title: 'BERT', authors: ['J. Devlin'], year: 2019, status: 'verified', errors: [], warnings: [],
    citation_contexts: [{ sentence: 'Later we reuse BERT.' }] };
  let verifyCalls = 0;
  // Start-page fixtures: real reference statuses drive the row strips.
  const refs = (spec) => Object.entries(spec).flatMap(([status, n]) => Array.from({ length: n }, (_, i) => ({
    ref_uid: status + i, title: status + ' ' + i, status,
    errors: status === 'error' ? [{ error_type: 'year' }] : status === 'unverified' ? [{ error_type: 'unverified' }] : [],
    warnings: status === 'warning' ? [{ warning_type: 'venue' }] : [],
  })));
  const ago = (minutes) => new Date(Date.now() - minutes * 60000).toISOString();
  const recent = [
    { id: 12, paper_title: 'Smith 2024 – Climate adaptation in coastal cities', source_type: 'file', status: 'in_progress', session_id: 's12',
      timestamp: ago(2), total_refs: 46, processed_refs: 18, results: [...refs({ verified: 14, warning: 3, error: 1 }), ...refs({ pending: 28 })] },
    // id 8 keeps no saved results so opening it still loads the document-review detail.
    { ...check, source_type: 'file', timestamp: ago(25), total_refs: 2, processed_refs: 2, refs_verified: 1, refs_with_errors: 1 },
    { id: 13, paper_title: 'Müller 2023 – Urban heat islands', source_type: 'file', status: 'completed', timestamp: ago(90), total_refs: 34,
      results: refs({ error: 2, warning: 3, verified: 27, unverified: 2 }) },
    { id: 9, paper_title: 'Literature review draft', source_type: 'text', status: 'completed', timestamp: ago(60 * 26), total_refs: 34, results: refs({ verified: 34 }) },
    ...[21, 22, 23].map((id, i) => ({ id, paper_title: 'Thesis ' + (i + 1) + '.pdf', source_type: 'file', status: 'completed', batch_id: 'b1',
      batch_label: 'Seminar theses (3 files)', timestamp: ago(60 * 24 * 5), total_refs: 20, results: refs({ verified: 17 - i * 2, unverified: 3 + i * 2 }) })),
  ];
  let emptyHistory = false;
  let healthCalls = 0;
  let recheckCalls = 0;
  const providers = [
    { provider: 'crossref', label: 'Crossref', status: 'ok', enabled: true },
    { provider: 'openalex', label: 'OpenAlex', status: 'ok', enabled: true },
    { provider: 'semantic_scholar', label: 'Semantic Scholar', status: 'timeout', enabled: true, detail: 'No answer within 20 seconds.' },
    { provider: 'dblp', label: 'DBLP', status: 'ok', enabled: true },
    { provider: 'local_dblp', label: 'DBLP snapshot', kind: 'local', status: 'ok', enabled: true },
  ];
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    const method = route.request().method();
    if (path === '/api/history') return route.fulfill({ json: emptyHistory ? [] : recent });
    if (path === '/api/llm-configs') return route.fulfill({ json: [{ id: 1, name: 'Local vLLM', provider: 'vllm', model: 'ds41', is_default: true, has_key: true }] });
    if (path === '/api/databases/health') {
      healthCalls += 1;
      return route.fulfill({ json: { checked_at: new Date().toISOString(), providers } });
    }
    if (path === '/api/recheck/8' && method === 'POST') {
      recheckCalls += 1;
      return route.fulfill({ json: { session_id: 'again', check_id: 30, original_id: 8 } });
    }
    if (path === '/api/folders') {
      if (method === 'POST') {
        folder = { id: 4, ...route.request().postDataJSON() };
        return route.fulfill({ status: 201, json: folder });
      }
      return route.fulfill({ json: folder ? [{ ...folder, check_count: Number(filed) }] : [] });
    }
    if (path === '/api/folders/4/checks') {
      if (method === 'PUT') {
        if (route.request().postDataJSON()?.check_ids?.[0] !== check.id) throw new Error('Unexpected move request');
        filed = true;
        return route.fulfill({ json: { moved: 1 } });
      }
      return route.fulfill({ json: filed ? [check] : [] });
    }
    if (path === '/api/folders/4/export' && new URL(route.request().url()).searchParams.get('fmt') === 'md') {
      return route.fulfill({ contentType: 'text/markdown', body: '# Folder report' });
    }
    if (path === '/api/folders/4/checks/8' && method === 'DELETE') {
      filed = false;
      return route.fulfill({ status: 204 });
    }
    if (path === '/api/history/8') return route.fulfill({ json: { ...check, results: [cited, repeated], total_refs: 2 } });
    if (path === '/api/paper-text/8') {
      return route.fulfill({ json: { available: true, truncated: false,
        text: 'Intro. Transformers were introduced by Vaswani et al. Later we reuse BERT. Later we reuse BERT.' } });
    }
    if (path === '/api/history/8/references/uid%3Ar1/verify' && method === 'POST') {
      verifyCalls += 1;
      const { corrected_reference: _unused, ...rest } = cited;
      return route.fulfill({ json: { reference: { ...rest, year: 2017, status: 'verified', errors: [],
        cited_metadata: { ...cited.cited_metadata, year: 2017 } } } });
    }
    return route.fulfill({ status: 404, json: { detail: 'Not configured in shell smoke' } });
  });
  await page.goto(url.href);
  const menu = page.getByRole('button', { name: 'Open menu' });
  await expect(menu).toBeVisible();
  await shot(page, 'shell-390-light');
  await expect(menu).toHaveAttribute('aria-expanded', 'false');
  await expect(page.locator('.cds--g10').filter({ has: menu })).toBeVisible();
  await menu.focus();
  await page.keyboard.press('Enter');
  await expect(menu).toHaveAttribute('aria-expanded', 'true');
  await expect(page.locator('.sidebar-drawer')).toHaveCSS('transform', 'matrix(1, 0, 0, 1, 0, 0)');
  await page.locator('.sidebar-backdrop').click({ position: { x: 380, y: 80 } });
  await expect(menu).toHaveAttribute('aria-expanded', 'false');
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('.cds--g100').filter({ has: menu })).toBeVisible();
  await expect(page.locator('html')).toHaveClass('dark');
  await page.setViewportSize({ width: 1200, height: 900 });
  await expect(menu).not.toBeVisible();
  console.log('Production shell: mobile keyboard, drawer, live OS theme and desktop visibility passed');
  await page.emulateMedia({ colorScheme: 'light' });
  await page.setViewportSize({ width: 1440, height: 900 });
  const sections = page.getByRole('navigation', { name: 'SourceVerifier sections' });
  await expect(sections.getByRole('button', { name: 'Recent checks' })).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('navigation', { name: 'Application' }).getByRole('button', { name: 'Settings' })).toBeVisible();
  await shot(page, 'shell-1440-light');
  const help = page.getByRole('link', { name: 'Help & support' });
  await help.click();
  await expect(page.getByRole('main', { name: 'Help' }).getByRole('heading', { name: 'First steps' })).toBeVisible();
  await checkA11y(page, 'Help page', 'main#main');
  await shot(page, 'shell-1440-help');
  await page.getByRole('link', { name: 'Back to recent checks' }).click();
  await expect(help).toBeFocused();
  await sections.getByRole('button', { name: 'Reference library' }).click();
  await expect(sections.getByRole('button', { name: 'Reference library' })).toHaveAttribute('aria-current', 'page');
  await sections.getByRole('button', { name: 'Recent checks' }).click();
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 1200, height: 900 });
  console.log('Production shell: header tabs, left rail and Help page passed');
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'My folders' }).click({ timeout: 5000 });
  await expect(page.getByRole('heading', { name: 'My folders' })).toBeFocused();
  await checkA11y(page, 'My folders', 'main');
  await page.getByRole('button', { name: 'New folder' }).click();
  const dialog = page.getByRole('dialog');
  const name = dialog.getByLabel('Folder name');
  await expect(name).toBeFocused();
  await name.fill('Course');
  await dialog.getByRole('button', { name: 'New folder' }).click();
  await expect(page.getByText('No checks in this folder yet.')).toBeVisible();
  await page.getByRole('button', { name: 'Add documents' }).click();
  await dialog.getByRole('checkbox', { name: 'Fixture paper' }).check();
  await dialog.getByRole('button', { name: 'Add documents' }).click();
  const folderChecks = page.getByRole('list', { name: 'Folder checks' });
  await expect(folderChecks.getByRole('button', { name: 'Fixture paper' })).toBeVisible();
  await page.getByRole('button', { name: 'Export results' }).click();
  await dialog.getByRole('radio', { name: 'Markdown' }).check();
  const [download] = await Promise.all([
    page.waitForEvent('download'), dialog.getByRole('button', { name: 'Export results' }).click(),
  ]);
  expect(download.suggestedFilename()).toBe('Course.md');
  await folderChecks.getByLabel('Actions for Fixture paper').click();
  await folderChecks.getByRole('button', { name: 'Remove from folder' }).click();
  await expect(page.getByText('No checks in this folder yet.')).toBeVisible();
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  const historyPaper = page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: 'Fixture paper', exact: true });
  await expect(historyPaper).toBeVisible();
  await historyPaper.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main', { name: 'SourceVerifier check workspace' })).toBeFocused();
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'My folders' }).click();
  const longName = 'WideName'.repeat(14);
  folder.name = longName;
  await page.setViewportSize({ width: 320, height: 800 });
  await page.getByRole('button', { name: 'New folder' }).click();
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  await expect(page.getByRole('button', { name: 'New folder' })).toBeFocused();
  // Refresh from the fixture with a long title so we exercise narrow dark mode.
  await menu.click();
  await page.locator('.sidebar-drawer').getByRole('button', { name: 'Recent checks' }).click();
  await menu.click();
  await page.locator('.sidebar-drawer').getByRole('button', { name: 'My folders' }).click();
  await page.getByRole('button', { name: longName, exact: true }).click();
  const foldersView = page.getByRole('main', { name: 'My folders' });
  await expect(foldersView.getByRole('heading', { name: longName })).toBeVisible();
  expect(await foldersView.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  await page.getByRole('button', { name: 'Add documents' }).click();
  await dialog.getByRole('button', { name: 'Upload new files instead' }).click();
  await expect(page.getByText('Upload to folder:')).toBeVisible();
  await expect(page.getByRole('tab', { name: 'Paste text' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Back to My folders' }).click();
  await expect(page.getByRole('heading', { name: 'My folders' })).toBeFocused();
  console.log('Production folders: keyboard focus, create, move, export download, unlink and Recent persistence passed');

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: 'Fixture paper', exact: true }).click();
  // Area 3: the original document and the corrections overview moved to "More views".
  const moreViews = page.getByRole('button', { name: 'More views' });
  await moreViews.click();
  await page.getByRole('menuitem', { name: 'Original document' }).click();
  const review = page.getByRole('region', { name: 'Document review' });
  const selectedRef = review.getByRole('region', { name: 'Selected reference' });
  await expect(selectedRef.getByRole('heading', { name: 'Position 1: Attention is all you need' })).toBeVisible();
  const anchor = review.getByRole('button', { name: 'Transformers were introduced by Vaswani et al. (Review position 1, passage 1)' });
  await expect(anchor).toBeVisible();
  await expect(review.getByRole('button', { name: /Review position 2/ })).toHaveCount(0);
  await review.getByRole('button', { name: /^P2 — Position 2: BERT/ }).click();
  await expect(selectedRef.getByText(/Appears several times/)).toBeVisible();
  await checkA11y(page, 'Document review', '.document-review');
  await anchor.focus();
  await page.keyboard.press('Enter');
  const heading = selectedRef.getByRole('heading', { name: 'Position 1: Attention is all you need' });
  await expect(heading).toBeFocused();
  await selectedRef.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(selectedRef.getByText('applied', { exact: true })).toBeVisible();
  await expect(selectedRef.getByRole('button', { name: 'Remove' })).toHaveCount(0);
  await page.getByRole('button', { name: 'Back to the document view' }).click();
  await moreViews.click();
  await page.getByRole('menuitem', { name: 'Corrections overview' }).click();
  await expect(page.getByRole('button', { name: /Restore/ })).toBeVisible();
  if (verifyCalls !== 1) throw new Error('Expected exactly one correction request, got ' + verifyCalls);
  console.log('Production document review: unique anchor, ambiguity notice, keyboard jump, Apply shared with Corrections passed');

  // ---- Area 2: start page, Recent checks, overflow menu, databases drawer ----
  folder.name = 'Course';
  await page.emulateMedia({ colorScheme: 'light' });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  const start = page.getByRole('main', { name: 'SourceVerifier check workspace' });
  await expect(start.getByRole('heading', { level: 1, name: 'Check a document' })).toBeVisible();
  const tabs = start.getByRole('tablist', { name: 'How to add the document' });
  await expect(tabs.getByRole('tab')).toHaveText(['Upload file', 'Paste text', 'Bulk']);
  await expect(tabs.getByRole('tab', { name: 'Upload file' })).toHaveAttribute('aria-selected', 'true');
  await expect(start.getByText('Extraction model: vllm / ds41')).toBeVisible();
  await tabs.getByRole('tab', { name: 'Upload file' }).focus();
  await page.keyboard.press('ArrowRight');
  await expect(tabs.getByRole('tab', { name: 'Paste text' })).toBeFocused();
  await start.getByRole('textbox', { name: 'Pasted text' }).fill('Smith, J. (2020). Coastal flooding. Nature Climate Change.');
  await expect(start.getByText('About 8 words pasted')).toBeVisible();
  await expect(start.getByRole('button', { name: 'Check references' })).toBeEnabled();
  await start.getByRole('button', { name: 'Clear' }).click();
  await tabs.getByRole('tab', { name: 'Bulk' }).click();
  await expect(start.getByText('Drag several files or a ZIP archive here')).toBeVisible();
  await expect(start.getByRole('button', { name: 'Check 0 files' })).toBeDisabled();
  await start.getByRole('button', { name: 'Enter URLs or arXiv IDs instead' }).click();
  await expect(start.getByPlaceholder(/Enter one URL or ArXiv ID per line/)).toBeVisible();
  await start.getByRole('button', { name: 'Upload files instead' }).click();
  await tabs.getByRole('tab', { name: 'Upload file' }).click();
  console.log('Production start page: contained tabs, keyboard, paste word count, bulk and kept URL list passed');

  const list = page.getByRole('region', { name: 'Recent checks' });
  await expect(list.getByText('Each square is one reference:')).toBeVisible();
  await expect(list.locator('li.sv-recent__row')).toHaveCount(5);
  await expect(list.getByText('Checking, 18 of 46')).toBeVisible();
  await expect(list.getByText('5 questions for you.')).toBeVisible();
  await expect(list.locator('li', { hasText: 'Literature review draft' }).getByText('All good.')).toBeVisible();
  await expect(list.getByText('15 references likely don’t exist.')).toBeVisible();
  await expect(list.getByRole('img', { name: /^34 references: 2 error, 3 warning, 27 verified, 2 unverified$/ })).toBeVisible();
  await checkA11y(page, 'Start page', 'main');
  await shot(page, 'start-1440');

  const more = list.getByRole('button', { name: 'More actions for Fixture paper' });
  await more.click();
  const rowMenu = page.getByRole('menu', { name: 'Actions for Fixture paper' });
  await expect(rowMenu.getByRole('menuitem')).toHaveText(['Open check', 'Move to folder', 'Share results', 'Check again', 'Rename', 'Delete check']);
  await expect(rowMenu.getByRole('menuitem', { name: 'Open check' })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await page.keyboard.press('ArrowRight');
  const folderMenu = page.getByRole('menu', { name: 'Move to folder' });
  await expect(folderMenu.getByRole('menuitem', { name: /^Course/ })).toBeFocused();
  await expect(folderMenu.getByRole('menuitem', { name: 'New folder…' })).toBeVisible();
  await checkA11y(page, 'Row menu', '.sv-overflow');
  await shot(page, 'start-1440-menu');
  await page.keyboard.press('Enter');
  await expect(list.getByText('Moved “Fixture paper” to Course.')).toBeVisible();
  await expect(page.getByRole('menu')).toHaveCount(0);
  if (!filed) throw new Error('Move to folder did not file the check');
  await more.click();
  await page.keyboard.press('Escape');
  await expect(more).toBeFocused();
  await more.click();
  await rowMenu.getByRole('menuitem', { name: 'Delete check' }).click();
  const confirm = page.getByRole('dialog', { name: 'Delete check' });
  await expect(confirm.getByText(/This cannot be undone/)).toBeVisible();
  await confirm.getByRole('button', { name: 'Cancel' }).click();
  await expect(confirm).toHaveCount(0);
  await more.click();
  await rowMenu.getByRole('menuitem', { name: 'Check again' }).click();
  await expect(list.getByText('Checking “Fixture paper” again.')).toBeVisible();
  if (recheckCalls !== 1) throw new Error('Expected one recheck request, got ' + recheckCalls);
  console.log('Production Recent checks: rows, strips, legend, overflow menu keyboard, move to folder, check again, delete confirmation passed');

  const databases = page.getByRole('button', { name: 'Databases · 1 issue' });
  await databases.click();
  const drawer = page.getByRole('dialog', { name: 'Database availability' });
  await expect(drawer.getByText('4 of 5 available')).toBeVisible();
  await expect(drawer.getByRole('listitem').first()).toContainText('Semantic Scholar');
  await expect(drawer.getByRole('button', { name: 'Close database availability' })).toBeFocused();
  await checkA11y(page, 'Databases drawer', '.sv-db__drawer');
  await shot(page, 'start-1440-databases');
  const before = healthCalls;
  await drawer.getByRole('button', { name: 'Check again' }).click();
  await expect.poll(() => healthCalls).toBeGreaterThan(before);
  await page.keyboard.press('Escape');
  await expect(drawer).toHaveCount(0);
  await expect(databases).toBeFocused();
  console.log('Production databases drawer: trigger, problem rows first, focus, Check again and Escape passed');

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(list.locator('li.sv-recent__row').first()).toBeVisible();
  const overflowX = await page.evaluate(() => [document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ...[...document.querySelectorAll('main, .sv-recent__row, .sv-input')].map((el) => el.scrollWidth - el.clientWidth)]);
  if (overflowX.some((delta) => delta > 0)) throw new Error('Horizontal overflow at 390 px: ' + overflowX.join(','));
  await checkA11y(page, 'Start page 390', 'main');
  await shot(page, 'start-390');
  await page.evaluate(() => document.querySelector('main').scrollTo(0, 520));
  await shot(page, 'start-390-list');
  console.log('Production start page 390 px: stacked rows without horizontal scroll passed');

  emptyHistory = true;
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.reload();
  await expect(page.getByRole('heading', { name: 'No checks yet' })).toBeVisible();
  await expect(page.getByText('Each square is one reference:')).toHaveCount(0);
  await checkA11y(page, 'Empty start page', 'main');
  await shot(page, 'start-1440-empty');
  console.log('Production start page: empty state passed');

} finally {
  await browser.close();
}

// Release Chromium's document/axe/canvas state before exercising Area 3.
const detailBrowser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const context = await detailBrowser.newContext({ viewport: { width: 1440, height: 1000 }, colorScheme: 'light' });
  const page = await context.newPage();
  page.on('pageerror', (error) => console.error(error));
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [{ id: 1, name: 'Local vLLM', provider: 'vllm', model: 'ds41', is_default: true, has_key: true }] });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
  await page.goto(url.href);
  await verifyDetail(page, { expect, checkA11y, shot });
} finally {
  await detailBrowser.close();
}

// Area 4 runs in a browser of its own for the same reason.
const pagesBrowser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const context = await pagesBrowser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: 'light' });
  const page = await context.newPage();
  page.on('pageerror', (error) => console.error(error));
  await page.goto(url.href);
  await verifyArea4(page, { expect, checkA11y, shot });
} finally {
  await pagesBrowser.close();
}
