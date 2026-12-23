import { expect, test } from '@playwright/test';
import { openRecentCheck } from './helpers.js';

const checks = ['First fixture paper', 'Second fixture paper'].map((paper_title, index) => ({
  id: index + 1, paper_title, status: 'completed', total_refs: 0, results: [],
}));

async function mockHistoryAndLibrary(page, { empty = false } = {}) {
  const items = empty ? [] : checks.map(({ id, paper_title }) => ({
    identity_key: `synthetic-${id}`, title: `Fixture reference ${id}`, times_seen: 1,
    last_seen_check_id: id, last_seen_paper_title: paper_title,
  }));
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return route.fulfill({ json: checks });
    if (path === '/api/references/seen') return route.fulfill({ json: { total: items.length, items } });
    const check = checks.find(({ id }) => path === `/api/history/${id}`);
    if (check) return route.fulfill({ json: check });
    return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
  });
}

const section = (page, name) => page.getByRole('navigation', { name: 'SourceVerifier sections', exact: true })
  .getByRole('button', { name, exact: true });

for (const [label, target] of [['a different check', checks[1]], ['the selected check', checks[0]]]) {
  test(`Library “Last seen in” opens ${label} in Checks`, async ({ page }) => {
    await mockHistoryAndLibrary(page);
    await page.goto('/');
    const initial = page.getByRole('heading', { name: checks[0].paper_title });
    await openRecentCheck(page, checks[0].paper_title);
    await expect(initial).toBeVisible();

    const libraryTab = section(page, 'Reference library');
    await libraryTab.click();
    await expect(libraryTab).toHaveAttribute('aria-current', 'page');
    const library = page.getByRole('heading', { name: 'Reference library' });
    await expect(library).toBeVisible();
    const lastSeen = page.getByRole('table', { name: 'References' })
      .getByRole('button', { name: target.paper_title, exact: true });
    if (target === checks[0]) {
      await lastSeen.focus();
      await lastSeen.press('Enter');
    } else {
      await lastSeen.click();
    }

    await expect(section(page, 'Recent checks')).toHaveAttribute('aria-current', 'page');
    await expect(library).toBeHidden();
    await expect(page.getByRole('heading', { name: target.paper_title })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'Check views' });
    const references = tabs.getByRole('tab', { name: 'References', exact: true });
    const chat = tabs.getByRole('tab', { name: 'Chat & summarize' });
    await expect(references).toHaveAttribute('aria-selected', 'true');
    await references.focus();
    await references.press('ArrowRight');
    await expect(chat).toBeFocused();
    await expect(chat).toHaveAttribute('aria-selected', 'true');
    await chat.press('ArrowLeft');
    await expect(references).toBeFocused();
  });
}

test('the empty Library starts a new check without reopening the previous one', async ({ page }) => {
  await mockHistoryAndLibrary(page, { empty: true });
  await page.goto('/');
  await openRecentCheck(page, checks[0].paper_title);
  const previous = page.getByRole('heading', { name: checks[0].paper_title });
  await expect(previous).toBeVisible();
  await section(page, 'Reference library').click();
  await page.getByRole('button', { name: 'Check a document', exact: true }).click();
  await expect(section(page, 'Recent checks')).toHaveAttribute('aria-current', 'page');
  await expect(page.getByRole('heading', { name: 'Check a document' })).toBeVisible();
  await expect(page.getByRole('tablist', { name: 'Check views' })).toBeHidden();
  await expect(previous).toBeVisible(); // Still listed in Recent checks, not open.
});

test('Manage library removes references from exactly one selected scan, not the whole library', async ({ page }) => {
  await mockHistoryAndLibrary(page);
  const timestamp = '2026-01-01 10:00:00';
  await page.route('**/api/references/seen/checks', route => route.fulfill({ json: { checks: [
    { id: 1, title: 'Same document.pdf', timestamp },
    { id: 2, title: 'Same document.pdf', timestamp: '2026-01-01 10:00:34' },
  ] } }));
  const listed = [];
  let releaseSelectedRows;
  const selectedRowsReady = new Promise(resolve => { releaseSelectedRows = resolve; });
  await page.route('**/api/references/seen?**', async route => {
    const id = Number(new URL(route.request().url()).searchParams.get('check_id'));
    if (id === 2) await selectedRowsReady;
    listed.push(id);
    return route.fulfill({ json: {
      total: 2, matched: id ? 1 : 2,
      items: (id ? [id] : [1, 2]).map(index => ({ identity_key: 'fixture-' + index, title: 'Reference ' + index })),
      ...(id ? { check: { removed: 1, kept: 0 } } : {}),
    } });
  });
  const previews = []; // StrictMode may read a preview twice.
  const deletions = [];
  let planChanged = false;
  page.on('request', request => {
    if (request.method() === 'DELETE') deletions.push([new URL(request.url()).pathname, request.headers()['if-match']]);
  });
  await page.route('**/api/check/*/library-references', route => {
    if (route.request().method() === 'GET') {
      previews.push(new URL(route.request().url()).pathname);
      return route.fulfill({ json: { removed: 1, kept: planChanged ? 1 : 0 }, headers: { etag: planChanged ? '"new-plan"' : '"old-plan"' } });
    }
    if (route.request().headers()['if-match'] === '"old-plan"') {
      planChanged = true;
      return route.fulfill({ status: 412, json: { detail: 'Removal plan changed' } });
    }
    return route.fulfill({ json: { removed: 1, kept: 1 } });
  });

  await page.goto('/');
  await section(page, 'Reference library').click();
  const filter = page.getByRole('combobox', { name: 'Show the references of one check' });
  await filter.selectOption('1'); // Enter the menu flow while another scan is already selected.
  await expect(page.getByRole('region', { name: 'References of this check' })).toBeVisible();
  await page.getByRole('button', { name: 'Manage library' }).click();
  await expect(page.getByRole('menuitem', { name: 'Clear library' })).toBeVisible();
  await page.getByRole('menuitem', { name: 'Remove references from one document…' }).click();
  await expect(filter).toBeFocused();
  await expect(filter).toHaveValue('');
  await expect(filter.getByRole('option', { name: /#1 .*Same document\.pdf/ })).toHaveCount(1);
  await expect(page.getByText('Reference 1', { exact: true })).toBeVisible();
  await filter.selectOption({ label: await filter.getByRole('option', { name: /#2 .*Same document\.pdf/ }).textContent() });
  await expect(page.getByText('Reference 1', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('button', { name: /Remove “Reference 1”/ })).toHaveCount(0);
  releaseSelectedRows();
  await page.getByRole('region', { name: 'References of this check' }).getByRole('button', { name: 'Remove these references' }).click();
  const dialog = page.getByRole('dialog', { name: 'Remove references from library' });
  await expect(dialog.getByText(/Same document\.pdf .*#2/)).toBeVisible();
  await expect(dialog.getByText(/1 reference will be removed/)).toBeVisible();
  expect(new Set(previews)).toEqual(new Set(['/api/check/2/library-references']));
  expect(deletions).toEqual([]);

  const confirm = dialog.getByRole('button', { name: 'Remove from library' });
  const cancel = dialog.getByRole('button', { name: 'Cancel' });
  await expect(cancel).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(confirm).toBeFocused();
  const [ring, surface] = await confirm.evaluate(button => [getComputedStyle(button).outlineColor, getComputedStyle(button).backgroundColor]
    .map(color => color.match(/[\d.]+/g).slice(0, 3).map(part => { const c = part / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; }))
    .map(([red, green, blue]) => 0.2126 * red + 0.7152 * green + 0.0722 * blue));
  expect((Math.max(ring, surface) + 0.05) / (Math.min(ring, surface) + 0.05), 'focus ring on the red button').toBeGreaterThanOrEqual(3);
  listed.length = 0;
  await page.keyboard.press('Enter');
  await expect(dialog.getByRole('alert')).toHaveText(/library changed/i);
  await expect(cancel).toBeFocused();
  await expect.poll(() => [...new Set(listed)]).toEqual([2]);
  await expect(dialog.getByText(/1 reference will be removed. 1 stays/)).toBeVisible();
  expect(new Set(previews)).toEqual(new Set(['/api/check/2/library-references']));
  expect(deletions).toEqual([['/api/check/2/library-references', '"old-plan"']]);

  await confirm.click();
  await expect(page.getByText(/Removed 1 reference of .*Same document\.pdf/)).toBeVisible();
  expect(deletions).toEqual([
    ['/api/check/2/library-references', '"old-plan"'],
    ['/api/check/2/library-references', '"new-plan"'],
  ]);
});
