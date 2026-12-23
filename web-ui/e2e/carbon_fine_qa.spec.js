import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const check = { id: 401, paper_title: 'Synthetic cancelled check', status: 'cancelled', total_refs: 0, processed_refs: 0, results: [] };
const batch = { batch_id: 'fixture-batch', batch_label: 'Synthetic batch', checks: [check] };

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    switch (path) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      case '/api/history': return route.fulfill({ json: [check] });
      case '/api/history/401': return route.fulfill({ json: check });
      case '/api/batch/fixture-batch': return route.fulfill({ json: batch });
      default: return route.fulfill({ status: 404, json: { detail: 'Not in the fixture' } });
    }
  });
});

const pages = [
  ['/', 'Check a document'],
  ['/folders', 'My folders'],
  ['/library', 'Reference library'],
  ['/stats', 'Statistics'],
  ['/settings', 'Settings'],
  ['/help', 'Help'],
  ['/check/401', check.paper_title],
  ['/batch/fixture-batch', batch.batch_label],
  ['/batch/missing', 'Couldn’t load this batch'],
  ['/missing', 'Page not found'],
];

for (const [path, title] of pages) {
  test(`mobile landmarks and page heading: ${path}`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole('banner')).toHaveCount(1);
    const main = page.getByRole('main');
    await expect(main).toHaveCount(1);
    const heading = main.getByRole('heading', { name: title, exact: true });
    await expect(heading).toBeVisible();
    const scan = await new AxeBuilder({ page }).withRules(['page-has-heading-one', 'region', 'skip-link']).analyze();
    expect.soft(scan.violations.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }))).toEqual([]);
    await expect(main.getByRole('heading', { level: 1, name: title, exact: true })).toBeVisible({ timeout: 1000 });
    await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);
    const skip = page.getByRole('link', { name: 'Skip to content' });
    await expect(skip).toHaveAttribute('href', '#main');
    await expect(page.locator('#main')).toHaveCount(1);
    await skip.focus();
    await page.keyboard.press('Enter');
    await expect(main).toBeFocused();
  });
}

test('Help returns to the originating check after reload, or to Recent checks on direct entry', async ({ page }) => {
  await page.goto('/check/401');
  await expect(page.getByText('Cancelled before extraction')).toBeVisible();
  await page.getByRole('link', { name: 'Help & support' }).click();
  await expect(page).toHaveURL('/help');
  await page.reload();
  await expect(page.getByRole('main', { name: 'Help' })).toBeVisible();
  await page.getByRole('button', { name: 'Back to check' }).click();
  await expect(page).toHaveURL('/check/401');
  await expect(page.getByText('Cancelled before extraction')).toBeVisible();
  await page.goto('/help');
  await page.reload();
  await page.getByRole('link', { name: 'Back to recent checks' }).click();
  await expect(page).toHaveURL('/');
});

test('missing batch offers working Retry and Back to recent checks', async ({ page }) => {
  await page.goto('/batch/missing');
  await expect(page.getByRole('link', { name: 'Back to recent checks' })).toBeVisible();
  const retry = page.waitForRequest(request => new URL(request.url()).pathname === '/api/batch/missing');
  await page.getByRole('button', { name: 'Retry' }).click();
  await retry;
  await page.getByRole('link', { name: 'Back to recent checks' }).click();
  await expect(page).toHaveURL('/');
});
