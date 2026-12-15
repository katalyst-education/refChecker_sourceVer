import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { openSettings } from './helpers.js';

const responses = {
  '/api/auth/providers': { providers: [], multiuser: false },
  '/api/llm-configs': [],
  '/api/history': [],
  '/api/settings': {
    extraction_mode: { value: 'cascade' },
    max_concurrent_checks: { value: '6', min: 1, max: 20 },
    db_path: { value: '' },
  },
  '/api/version': { version: 'test' },
  '/api/authenticated-sources/session': { active: false },
  '/api/databases/download/status': { tasks: {} },
  '/api/settings/semantic-scholar': { has_key: false },
  '/api/settings/google-books': { has_key: false },
  '/api/settings/springer-nature': { has_key: false },
  '/api/settings/paperclip': { has_key: false },
  '/api/settings/contact-email': { contact_email: '' },
};

test.beforeEach(async ({ page }) => {
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() === 'GET' && Object.hasOwn(responses, path)) {
      return route.fulfill({ json: responses[path] });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto('/');
  await openSettings(page);
});

for (const section of ['General', 'API keys']) {
  test('Settings ' + section + ' has no critical axe violations', async ({ page }) => {
    const settings = page.getByRole('main', { name: 'Settings' });
    await settings.getByRole('button', { name: section, exact: true }).click();
    await expect(settings.getByRole('button', { name: 'Close settings' })).toBeVisible();
    const panel = settings.getByRole('region', { name: section, exact: true });
    if (section === 'General') {
      await expect(panel.locator('select')).toHaveCount(2);
      await panel.getByRole('button', { name: /Build local databases/ }).click();
      await expect(panel.locator('input[type="number"]')).toHaveCount(2);
    } else {
      await expect(panel.locator('input[type="number"]')).toHaveCount(4);
    }

    const { violations } = await new AxeBuilder({ page }).include('main.sv-settings').analyze();
    const critical = violations.filter(({ impact }) => impact === 'critical');
    expect(critical.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }))).toEqual([]);
  });
}

test('the OpenAlex year label focuses its field', async ({ page }) => {
  await page.getByRole('button', { name: /Build local databases/ }).click();
  await page.getByText('OpenAlex minimum year', { exact: true }).click();
  await expect(page.getByRole('spinbutton', { name: 'OpenAlex minimum year' })).toBeFocused({ timeout: 1000 });
});
