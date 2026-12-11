import { chromium, expect } from '@playwright/test';

// Exercise the production entry without credentials or a running backend.
const url = new URL(process.argv[2] || 'http://127.0.0.1:4175');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, colorScheme: 'light' });
  await page.route('**/api/**', (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [] } });
    if (path === '/api/history') return route.fulfill({ json: [] });
    return route.fulfill({ status: 404, json: { detail: 'Not configured in shell smoke' } });
  });
  await page.goto(url.href);
  const menu = page.getByRole('button', { name: 'Open menu' });
  await expect(menu).toBeVisible();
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
} finally {
  await browser.close();
}
