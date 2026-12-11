import AxeBuilder from '@axe-core/playwright';
import { chromium, expect } from '@playwright/test';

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
  await page.screenshot({ path: `${process.env.SHOT_DIR}/${name}.png` });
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
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    const method = route.request().method();
    if (path === '/api/history') return route.fulfill({ json: [check] });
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
  const help = page.getByRole('button', { name: 'Help & support' });
  await help.click();
  await expect(page.getByRole('group', { name: 'Help & support' }).getByText('First steps')).toBeVisible();
  await checkA11y(page, 'Help menu', '.sv-header');
  await shot(page, 'shell-1440-help');
  await page.keyboard.press('Escape');
  await expect(help).toBeFocused();
  await sections.getByRole('button', { name: 'Reference library' }).click();
  await expect(sections.getByRole('button', { name: 'Reference library' })).toHaveAttribute('aria-current', 'page');
  await sections.getByRole('button', { name: 'Recent checks' }).click();
  await page.emulateMedia({ colorScheme: 'dark' });
  await page.setViewportSize({ width: 1200, height: 900 });
  console.log('Production shell: header tabs, left rail and help popover passed');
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
  const historyPaper = page.locator('.sidebar-desktop').getByRole('button', { name: 'Fixture paper', exact: true });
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
  await page.getByRole('button', { name: longName + ' (0)' }).click();
  const foldersView = page.getByRole('main', { name: 'My folders' });
  await expect(foldersView.getByRole('heading', { name: longName })).toBeVisible();
  expect(await foldersView.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
  await page.getByRole('button', { name: 'Add documents' }).click();
  await dialog.getByRole('button', { name: 'Upload new files instead' }).click();
  await expect(page.getByText('Upload to folder:')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Paste Text' })).not.toBeVisible();
  await page.getByRole('button', { name: 'Back to My folders' }).click();
  await expect(page.getByRole('heading', { name: 'My folders' })).toBeFocused();
  console.log('Production folders: keyboard focus, create, move, export download, unlink and Recent persistence passed');

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.locator('.sidebar-desktop').getByText('Fixture paper').first().click();
  await page.getByRole('tab', { name: 'Document review' }).click();
  const review = page.getByRole('region', { name: 'Document review' });
  const selectedRef = review.getByRole('region', { name: 'Selected reference' });
  await expect(selectedRef.getByRole('heading', { name: 'Reference 1: Attention is all you need' })).toBeVisible();
  const anchor = review.getByRole('button', { name: 'Transformers were introduced by Vaswani et al. (Review reference 1, passage 1)' });
  await expect(anchor).toBeVisible();
  await expect(review.getByRole('button', { name: /Review reference 2/ })).toHaveCount(0);
  await review.getByRole('button', { name: /^Reference 2: BERT/ }).click();
  await expect(selectedRef.getByText(/Appears several times/)).toBeVisible();
  await checkA11y(page, 'Document review', '.document-review');
  await anchor.focus();
  await page.keyboard.press('Enter');
  const heading = selectedRef.getByRole('heading', { name: 'Reference 1: Attention is all you need' });
  await expect(heading).toBeFocused();
  await selectedRef.getByRole('button', { name: 'Apply fix' }).click();
  await expect(selectedRef.getByText('applied', { exact: true })).toBeVisible();
  await expect(selectedRef.getByRole('button', { name: 'Remove' })).toHaveCount(0);
  await page.getByRole('tab', { name: /^Corrections/ }).click();
  await expect(page.getByRole('button', { name: /Restore/ })).toBeVisible();
  if (verifyCalls !== 1) throw new Error('Expected exactly one correction request, got ' + verifyCalls);
  console.log('Production document review: unique anchor, ambiguity notice, keyboard jump, Apply fix shared with Corrections passed');
} finally {
  await browser.close();
}
