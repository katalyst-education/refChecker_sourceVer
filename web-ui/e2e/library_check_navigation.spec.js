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
