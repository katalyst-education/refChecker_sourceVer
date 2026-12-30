import assert from 'node:assert/strict';
import { chromium, expect } from '@playwright/test';

// Run against the standalone dev page; no backend, fixtures or user account.
const url = new URL('/carbon-spike.html', process.argv[2] || 'http://127.0.0.1:4174');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const page = await browser.newPage({ viewport: { width: 1200, height: 900 } });
  const errors = [];
  page.on('pageerror', (error) => {
    errors.push(error.message);
    console.error(error);
  });
  await page.goto(url.href);
  const grid = page.getByTestId('spike-grid');
  await expect(grid).toHaveCSS('display', 'grid');
  const columns = () => grid.evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length);
  assert.equal(await columns(), 2);
  const launcher = page.getByRole('button', { name: 'Open modal' });
  const initialBackground = await page.getByTestId('spike-root').evaluate((el) => getComputedStyle(el).backgroundColor);
  assert.notEqual(initialBackground, 'rgba(0, 0, 0, 0)');
  await launcher.focus();
  await expect(launcher).toHaveCSS('padding-left', '15px');
  await expect(page.getByTestId('button-tertiary')).toHaveCSS('padding-left', '32px');
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('textbox')).toBeFocused();
  await page.mouse.click(5, 5);
  await expect(dialog).toBeVisible(); // Transactional dialogs ignore backdrop clicks.
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();
  await expect(launcher).toBeFocused();

  const overview = page.getByRole('tab', { name: 'Overview' });
  const details = page.getByRole('tab', { name: 'Details' });
  await overview.focus();
  await page.keyboard.press('ArrowRight');
  await expect(details).toBeFocused();
  await expect(overview).toHaveAttribute('aria-selected', 'true');
  await page.keyboard.press('Enter');
  await expect(details).toHaveAttribute('aria-selected', 'true');

  await page.getByText('g10 (light)', { exact: true }).click();
  await expect(page.getByTestId('theme-name')).toHaveText('g100');
  const darkBackground = await page.getByTestId('spike-root').evaluate((el) => getComputedStyle(el).backgroundColor);
  assert.notEqual(darkBackground, initialBackground);
  await launcher.click();
  await expect(dialog).toBeVisible();
  const backgroundToken = (locator) => locator.evaluate((el) => getComputedStyle(el).getPropertyValue('--cds-background').trim());
  assert.equal(await backgroundToken(dialog), await backgroundToken(page.getByTestId('spike-root')));
  await page.keyboard.press('Escape');
  await expect(dialog).not.toBeVisible();

  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await columns(), 1);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
  assert.deepEqual(errors, []);
  console.log('Carbon/Tailwind: responsive grid, theme, modal keyboard/focus and manual tabs passed');
} finally {
  await browser.close();
}
