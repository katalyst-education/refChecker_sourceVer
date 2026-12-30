import { expect, test } from '@playwright/test';
import { openRecentCheck } from './helpers.js';

const checks = [41, 52].map(id => ({
  id, paper_title: `Routing fixture ${id}`, status: 'completed', total_refs: 0, results: [],
}));
const detail = page => page.getByRole('tablist', { name: 'Check views' });
const paper = (page, id) => page.getByRole('heading', { name: `Routing fixture ${id}`, exact: true });

async function mockChecks(page, { getHistory, getDetail, getAuthMe, providers = [] } = {}) {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers } });
    if (path === '/api/auth/me') {
      return getAuthMe?.(route) ?? route.fulfill({ json: { user: { id: 1, name: 'Fixture user' } } });
    }
    if (path === '/api/llm-configs') return route.fulfill({ json: [] });
    if (path === '/api/history') return getHistory?.(route) ?? route.fulfill({ json: checks });
    if (path === '/api/references/seen') {
      const items = checks.map(({ id, paper_title }) => ({
        identity_key: 'fixture-' + id, title: 'Fixture reference ' + id, times_seen: 1,
        last_seen_check_id: id, last_seen_paper_title: paper_title,
      }));
      return route.fulfill({ json: { total: items.length, items } });
    }
    if (path.startsWith('/api/history/')) {
      const check = checks.find(({ id }) => path === `/api/history/${id}`);
      if (check) return getDetail?.(route, check) ?? route.fulfill({ json: check });
    }
    return route.fulfill({ status: 404, json: { detail: 'Not in fixture' } });
  });
}

test('check selection, reload and browser traversal resolve the URL', async ({ page }) => {
  await mockChecks(page);
  await page.goto('/?viewers=1#notes');
  await openRecentCheck(page, checks[0].paper_title);
  await expect(page).toHaveURL(/\/check\/41\?viewers=1#notes$/);
  await expect(detail(page)).toBeVisible();
  await page.reload();
  await expect(paper(page, 41)).toBeVisible();
  await expect(detail(page)).toBeVisible();
  await page.getByRole('navigation', { name: 'SourceVerifier sections' })
    .getByRole('button', { name: 'Recent checks', exact: true }).click();
  await openRecentCheck(page, checks[1].paper_title);
  await expect(page).toHaveURL(/\/check\/52\?viewers=1#notes$/);
  await page.goBack();
  await expect(detail(page)).toBeHidden();
  await page.goBack();
  await expect(paper(page, 41)).toBeVisible();
  await expect(detail(page)).toBeVisible();
  await page.goBack();
  await expect(detail(page)).toBeHidden();
  await page.goForward();
  await expect(paper(page, 41)).toBeVisible();
  await expect(detail(page)).toBeVisible();
  await page.goForward();
  await expect(detail(page)).toBeHidden();
  await page.goForward();
  await expect(paper(page, 52)).toBeVisible();
  await expect(detail(page)).toBeVisible();
});

test('a deep link can load before the recent-history list and retains unrelated URL state', async ({ page }) => {
  let releaseHistory;
  const historyReady = new Promise(resolve => { releaseHistory = resolve; });
  await mockChecks(page, {
    providers: ['github'],
    getHistory: async route => { await historyReady; await route.fulfill({ json: checks }); },
  });
  try {
    await page.goto('/check/52?auth_error=denied&keep=yes#anchor');
    await expect(paper(page, 52)).toBeVisible();
    await expect(detail(page)).toBeVisible();
    await expect(page).toHaveURL(/\/check\/52\?keep=yes#anchor$/);
    const historyResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/history');
    releaseHistory();
    await historyResponse;
    await expect(detail(page)).toBeVisible();
    await expect(paper(page, 52)).toBeVisible();
  } finally {
    releaseHistory();
  }
});

test('OAuth can return to the requested check after redirecting to the app root', async ({ page }) => {
  let signedIn = false;
  await mockChecks(page, {
    providers: ['github'],
    getAuthMe: route => signedIn
      ? route.fulfill({ json: { user: { id: 1, name: 'Fixture user' } } })
      : route.fulfill({ status: 401 }),
  });
  await page.route('**/api/auth/login/github', route => {
    signedIn = true;
    return route.fulfill({ status: 302, headers: { location: '/' } });
  });
  await page.goto('/check/52?keep=yes#anchor');
  await page.getByRole('button', { name: 'Continue with GitHub' }).click();
  await expect(page).toHaveURL(url => url.pathname + url.search + url.hash === '/check/52?keep=yes#anchor');
  await expect(paper(page, 52)).toBeVisible();
  await expect(detail(page)).toBeVisible();
});

test('Folders and Library have restorable URLs and browser history', async ({ page }) => {
  await mockChecks(page);
  await page.goto('/');
  const sections = page.getByRole('navigation', { name: 'SourceVerifier sections' });
  const folders = sections.getByRole('button', { name: 'My folders' });
  const library = sections.getByRole('button', { name: 'Reference library' });
  await folders.click();
  await expect(page).toHaveURL('/folders');
  await page.reload();
  await expect(folders).toHaveAttribute('aria-current', 'page');
  await library.click();
  await expect(page).toHaveURL('/library');
  await page.goBack();
  await expect(folders).toHaveAttribute('aria-current', 'page');
  await page.goForward();
  await expect(library).toHaveAttribute('aria-current', 'page');
});

test('browser traversal restores batch context only on the batch child', async ({ page }) => {
  const batchId = 'synthetic-batch';
  const batchLabel = 'Routing fixture batch';
  const child = { ...checks[0], batch_id: batchId, batch_label: batchLabel };
  await mockChecks(page, {
    getHistory: route => route.fulfill({ json: [child, checks[1]] }),
    getDetail: (route, check) => route.fulfill({ json: check.id === child.id ? child : check }),
  });
  await page.route('**/api/batch/' + batchId, route => route.fulfill({
    json: { batch_id: batchId, batch_label: batchLabel, checks: [child], total: 1 },
  }));
  await page.goto('/');
  await openRecentCheck(page, batchLabel);
  await expect(page).toHaveURL('/batch/' + batchId);
  await page.reload();
  await page.getByRole('button', { name: 'Open →', exact: true }).click();
  await expect(paper(page, 41)).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL('/batch/' + batchId);
  await expect(page.getByRole('button', { name: 'Open →', exact: true })).toBeVisible();
  await page.goForward();
  await expect(paper(page, 41)).toBeVisible();
  const backToBatch = page.getByRole('button', { name: '← Back to batch', exact: true });
  await expect(backToBatch).toBeVisible();

  await page.getByRole('button', { name: 'Reference library', exact: true }).click();
  await page.getByRole('table', { name: 'References' })
    .getByRole('button', { name: checks[1].paper_title, exact: true }).click();
  await expect(paper(page, 52)).toBeVisible();
  await expect(backToBatch).toBeHidden();
  await page.goBack();
  await expect(page).toHaveURL('/library');
  await page.goBack();
  await expect(paper(page, 41)).toBeVisible();
  await expect(backToBatch).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL('/library');
  await page.goForward();
  await expect(paper(page, 52)).toBeVisible();
  await expect(backToBatch).toBeHidden();
});

test('Forward revalidates the batch context of an older Library check still loading on Back', async ({ page }) => {
  const batchId = 'synthetic-batch';
  const batchLabel = 'Routing fixture batch';
  const child = { ...checks[0], batch_id: batchId, batch_label: batchLabel };
  const olderChild = { ...checks[1], batch_id: batchId };
  let releaseFirst;
  let holdFirst = true;
  const firstReady = new Promise(resolve => { releaseFirst = resolve; });
  await mockChecks(page, {
    getHistory: route => route.fulfill({ json: [child] }),
    getDetail: async (route, check) => {
      if (check.id === child.id) return route.fulfill({ json: child });
      if (holdFirst) await firstReady;
      return route.fulfill({ json: olderChild });
    },
  });
  await page.route('**/api/batch/' + batchId, route => route.fulfill({
    json: { batch_id: batchId, batch_label: batchLabel, checks: [child], total: 1 },
  }));
  try {
    await page.goto('/');
    await openRecentCheck(page, batchLabel);
    await page.getByRole('button', { name: 'Open →', exact: true }).click();
    await expect(paper(page, 41)).toBeVisible();
    await page.getByRole('button', { name: 'Reference library', exact: true }).click();
    const firstRequest = page.waitForRequest(/\/api\/history\/52$/);
    await page.getByRole('table', { name: 'References' })
      .getByRole('button', { name: checks[1].paper_title, exact: true }).click();
    await firstRequest;
    await page.goBack();
    await expect(page).toHaveURL('/library');
    await page.goBack();
    await expect(paper(page, 41)).toBeVisible();
    holdFirst = false;
    await page.goForward();
    await expect(page).toHaveURL('/library');
    await page.goForward();
    await expect(paper(page, 52)).toBeVisible();
    await expect(page.getByRole('button', { name: '← Back to batch', exact: true })).toBeVisible();
  } finally {
    releaseFirst();
  }
});

test('invalid paths and missing checks explain the failure and offer a way back', async ({ page }) => {
  await mockChecks(page);
  const requested = [];
  page.on('request', request => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith('/api/history/')) requested.push(path);
  });
  await page.goto('/check/not-an-id?keep=yes#anchor');
  await expect(page).toHaveURL(/\/check\/not-an-id\?keep=yes#anchor$/);
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  expect(requested).toEqual([]);
  await page.goto('/check/99');
  await expect(page.getByRole('heading', { name: 'Check not found' })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('may have been deleted');
  await expect(detail(page)).toBeHidden();
  expect(requested).toEqual(['/api/history/99']);
  await page.getByRole('link', { name: 'Back to recent checks' }).click();
  await expect(page.getByRole('heading', { name: 'Check a document' })).toBeVisible();
});

test('Back between two checks ignores an older detail response and revalidates access', async ({ page }) => {
  let denyFirst = false;
  let holdFirst = false;
  let releaseFirst;
  const firstReady = new Promise(resolve => { releaseFirst = resolve; });
  await mockChecks(page, {
    getDetail: async (route, check) => {
      if (check.id === 41 && denyFirst) return route.fulfill({ status: 403, json: { detail: 'Forbidden' } });
      if (check.id === 41 && holdFirst) await firstReady;
      return route.fulfill({ json: check });
    },
  });
  await page.goto('/');
  await openRecentCheck(page, checks[0].paper_title);
  await expect(paper(page, 41)).toBeVisible();
  await page.getByRole('button', { name: 'Reference library', exact: true }).click();
  await page.getByRole('table', { name: 'References' })
    .getByRole('button', { name: checks[1].paper_title, exact: true }).click();
  await expect(paper(page, 52)).toBeVisible();
  try {
    holdFirst = true;
    const firstRequest = page.waitForRequest(/\/api\/history\/41$/);
    await page.goBack();
    await expect(page).toHaveURL('/library');
    await page.goBack();
    await firstRequest;
    await page.goForward();
    await expect(page).toHaveURL('/library');
    await page.goForward();
    await expect(paper(page, 52)).toBeVisible();
    const firstResponse = page.waitForResponse(/\/api\/history\/41$/);
    releaseFirst();
    await firstResponse;
    await expect(paper(page, 52)).toBeVisible();
    denyFirst = true;
    await page.goBack();
    await expect(page).toHaveURL('/library');
    await page.goBack();
    await expect(page.getByRole('heading', { name: 'This check could not be opened.' })).toBeVisible();
    await expect(page.getByRole('alert')).toContainText('does not have permission');
    await expect(detail(page)).toBeHidden();
    await expect(paper(page, 41)).toBeHidden();
  } finally {
    releaseFirst();
  }
});
