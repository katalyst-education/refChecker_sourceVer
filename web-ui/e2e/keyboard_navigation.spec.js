import { expect, test } from '@playwright/test';

// QA B32 / V6: skip link and tab order, the reference grid as one tab stop
// with arrow keys, Escape closes the reference card and returns focus.
const results = Array.from({ length: 14 }, (_, i) => ({
  ref_uid: 'kbd-' + (i + 1), entry_number: i + 1, title: 'Keyboard reference ' + (i + 1),
  status: i % 3 ? 'verified' : 'warning', warnings: i % 3 ? [] : [{ warning_type: 'year' }],
  citation_context: 'A synthetic passage [' + (i + 1) + '].',
}));
const check = { id: 491, paper_title: 'Synthetic keyboard check', paper_source: 'keyboard.docx', source_type: 'file',
  timestamp: new Date().toISOString(), status: 'completed', total_refs: results.length, results };

async function mockCheck(page) {
  await page.route('**/api/**', route => {
    const path = decodeURIComponent(new URL(route.request().url()).pathname);
    switch (path) {
      case '/api/auth/providers': return route.fulfill({ json: { providers: [] } });
      case '/api/history': return route.fulfill({ json: [{ ...check, results: undefined }] });
      case '/api/history/' + check.id: return route.fulfill({ json: check });
      case '/api/history/' + check.id + '/reextract-errors': return route.fulfill({ json: { operations: [] } });
      case '/api/llm-configs': return route.fulfill({ json: [] });
      default: return route.fulfill({ status: 404, json: {} });
    }
  });
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await mockCheck(page);
  await page.goto('/');
});

test('the first tab stop is the skip link, the rail comes after the page', async ({ page }) => {
  const skip = page.getByRole('link', { name: 'Skip to content' });
  // Navigation can finish before React mounts the shell. Do not focus it ourselves.
  await expect(skip).toBeAttached();
  await page.keyboard.press('Tab');
  await expect(skip).toBeFocused();
  await expect(skip).toBeInViewport();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('navigation', { name: 'Application' }).getByRole('button', { name: 'Settings' })).not.toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('main', { name: 'SourceVerifier check workspace' })).toBeFocused();
  // The rail stays on the left although it follows the page in the DOM.
  const rail = await page.getByRole('navigation', { name: 'Application' }).boundingBox();
  expect(rail.x).toBe(0);
});

test('the reference grid is one tab stop with arrow keys, Escape closes the card', async ({ page }) => {
  await page.getByRole('navigation', { name: 'SourceVerifier sections' }).getByRole('button', { name: 'Recent checks' }).click();
  await page.getByRole('region', { name: 'Recent checks' }).getByRole('button', { name: check.paper_title, exact: true }).click();
  const grid = page.getByRole('list', { name: 'References by status', exact: true });
  const cell = number => grid.getByRole('button', { name: new RegExp('^Reference ' + number + ':') });
  await expect(cell(1)).toHaveAttribute('aria-pressed', 'true');
  await expect(grid.locator('button[tabindex="0"]')).toHaveCount(1);

  await cell(1).focus();
  await page.keyboard.press('ArrowRight');
  await expect(cell(2)).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(cell(8)).toBeFocused(); // six columns
  await page.keyboard.press('Home');
  await expect(cell(1)).toBeFocused();
  await page.keyboard.press('End');
  await expect(cell(14)).toBeFocused();

  await page.keyboard.press('Enter');
  const card = page.getByRole('article', { name: 'Keyboard reference 14' });
  await expect(card).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(card).toHaveCount(0);
  await expect(cell(14)).toBeFocused();

  // Escape inside the card returns focus to the square that opened it.
  await page.keyboard.press('Enter');
  await card.getByRole('button', { name: 'Close reference card' }).focus();
  await page.keyboard.press('Escape');
  await expect(card).toHaveCount(0);
  await expect(cell(14)).toBeFocused();

  // Leaving the grid takes one Tab, not one per square.
  await cell(14).focus();
  await page.keyboard.press('Tab');
  expect(await grid.evaluate(list => list.contains(document.activeElement))).toBe(false);
});
