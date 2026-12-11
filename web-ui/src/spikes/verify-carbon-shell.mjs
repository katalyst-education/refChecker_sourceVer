import { chromium, expect } from '@playwright/test';

// Exercise the production entry without credentials or a running backend.
const url = new URL(process.argv[2] || 'http://127.0.0.1:4175');
const browser = await chromium.launch({ executablePath: process.env.CHROMIUM_EXECUTABLE });
try {
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, colorScheme: 'light' });
  page.on('pageerror', (error) => console.error(error));
  const check = { id: 8, paper_title: 'Fixture paper', paper_source: 'Fixture document', status: 'completed', source_type: 'text', timestamp: '2026-01-01T00:00:00Z' };
  let folder = null;
  let filed = false;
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
  await page.locator('.sidebar-desktop').getByRole('button', { name: 'My folders' }).click({ timeout: 5000 });
  await expect(page.getByRole('heading', { name: 'My folders' })).toBeFocused();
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
  await page.locator('.sidebar-desktop').getByRole('button', { name: 'My folders' }).click();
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
} finally {
  await browser.close();
}
