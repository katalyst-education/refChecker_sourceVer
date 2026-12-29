import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { openSettings } from './helpers.js';

// QA B80 / V33: the model selectors in Settings work with the keyboard alone,
// and two entries with the same model can be told apart.
const entries = [
  { id: 1, name: 'ds41', provider: 'vllm', model: 'ds41', endpoint: 'http://gpu01:8000', is_default: true, has_key: false },
  { id: 2, name: 'ds41 (GPU server)', provider: 'vllm', model: 'ds41', endpoint: 'http://gpu02:8000', is_default: false, has_key: false },
  { id: 3, name: 'other-model', provider: 'vllm', model: 'other-model', endpoint: 'http://gpu01:8000', is_default: false, has_key: false },
];
const selectors = ['Extraction LLM', 'Chat-with-PDF LLM', 'Summarize LLM', 'Reference texts LLM'];

const settings = page => page.getByRole('main', { name: 'Settings' });
const trigger = (page, heading) => settings(page).getByRole('button', { name: new RegExp('^' + heading) });
const menu = (page, heading) => settings(page).getByRole('group', { name: heading });

test.beforeEach(async ({ page }) => {
  const configs = [...entries];
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    const method = route.request().method();
    if (path === '/api/auth/providers') return route.fulfill({ json: { providers: [], multiuser: false } });
    if (path === '/api/history') return route.fulfill({ json: [] });
    if (path === '/api/llm-configs') return route.fulfill({ json: configs });
    if (method === 'DELETE' && path.startsWith('/api/llm-configs/')) {
      configs.splice(configs.findIndex(({ id }) => path.endsWith('/' + id)), 1);
      return route.fulfill({ json: {} });
    }
    if (path.startsWith('/api/llm-configs/')) return route.fulfill({ json: {} });
    return route.fulfill({ status: 404, json: {} });
  });
});

async function openModels(page) {
  await page.goto('/');
  await openSettings(page);
  await settings(page).getByRole('button', { name: 'Language models', exact: true }).click();
  await expect(trigger(page, selectors[0])).toHaveText('ds41 · gpu01:8000');
}

for (const heading of selectors) {
  test(heading + ': open, choose and close with the keyboard', async ({ page }) => {
    await openModels(page);
    const button = trigger(page, heading);
    await button.focus();
    await page.keyboard.press('Enter');
    await expect(button).toHaveAttribute('aria-expanded', 'true');
    const entry = name => menu(page, heading).getByRole('button', { name, exact: false }).and(page.locator('[data-menu-entry]'));
    await expect(entry('ds41 · gpu01:8000')).toBeFocused();
    await expect(entry('ds41 · gpu01:8000')).toHaveAttribute('aria-current', 'true');

    await page.keyboard.press('Tab');
    await expect(menu(page, heading).getByRole('button', { name: 'Edit configuration ds41 · gpu01:8000' })).toBeFocused();
    await page.keyboard.press('ArrowDown');
    await expect(entry('ds41 (GPU server)')).toBeFocused();
    expect(await entry('ds41 (GPU server)').evaluate(element => getComputedStyle(element).outlineStyle)).toBe('solid');
    await page.keyboard.press('Enter');
    await expect(menu(page, heading)).toHaveCount(0);
    await expect(button).toBeFocused();
    await expect(button).toHaveText('ds41 (GPU server)');

    await page.keyboard.press('Space');
    await expect(entry('ds41 (GPU server)')).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(menu(page, heading)).toHaveCount(0);
    await expect(button).toBeFocused();
    await expect(settings(page)).toBeVisible();
  });
}

test('edit, add and delete with the keyboard', async ({ page }) => {
  await openModels(page);
  const heading = 'Chat-with-PDF LLM';
  const button = trigger(page, heading);
  await button.focus();

  for (const [keys, title] of [[['Tab'], 'Edit LLM Configuration'], [['ArrowUp'], 'Add LLM Configuration']]) {
    await page.keyboard.press('Enter');
    await expect(menu(page, heading).locator('[aria-current]')).toBeFocused();
    for (const key of keys) await page.keyboard.press(key);
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: title })).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(0);
    await expect(settings(page)).toBeVisible();
    await expect(button).toBeFocused();
  }

  await page.keyboard.press('Enter');
  for (const key of ['ArrowDown', 'Tab', 'Tab', 'Enter']) await page.keyboard.press(key);
  await expect(menu(page, heading).getByRole('button', { name: 'Cancel' })).toBeFocused();
  await page.keyboard.press('Shift+Tab');
  await expect(menu(page, heading).getByRole('button', { name: 'Confirm delete ds41 (GPU server)' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(menu(page, heading).getByRole('listitem')).toHaveCount(2);
  await expect(menu(page, heading).locator('[aria-current]')).toBeFocused();
  // The model is unique now, so its host is no longer needed.
  await expect(button).toHaveText('ds41');
});

test.describe('with many entries', () => {
  const many = [...entries, ...Array.from({ length: 9 }, (_, index) => (
    { id: index + 4, name: 'model-' + (index + 4), provider: 'vllm', model: 'model-' + (index + 4), endpoint: 'http://gpu01:8000', is_default: false, has_key: false }))];

  for (const [width, height] of [[1440, 900], [1366, 768], [390, 844], [1280, 420]]) {
    test('the menu stays in the window and keeps "Add" in view (' + width + 'x' + height + ')', async ({ page }) => {
      await page.route('**/api/llm-configs', route => route.fulfill({ json: many }));
      await openModels(page);
      await page.setViewportSize({ width, height });
      for (const heading of selectors) {
        const button = trigger(page, heading);
        // Every place in the window that the trigger can be scrolled to.
        for (const block of ['start', 'center', 'end']) {
          await button.evaluate((element, position) => element.scrollIntoView({ block: position }), block);
          await button.click();
          const box = await menu(page, heading).boundingBox();
          const add = await menu(page, heading).getByRole('button', { name: 'Add LLM Configuration' }).boundingBox();
          const where = [heading, block].join(' ');
          expect(box.y, where).toBeGreaterThanOrEqual(0);
          expect(box.y + box.height, where).toBeLessThanOrEqual(height);
          expect(add.y, where).toBeGreaterThanOrEqual(box.y);
          expect(add.y + add.height, where).toBeLessThanOrEqual(box.y + box.height);
          await page.keyboard.press('ArrowUp');
          await page.keyboard.press('ArrowUp');
          await expect(menu(page, heading).getByRole('button', { name: /^model-12/ })).toBeInViewport({ ratio: 0.9 });
          await page.keyboard.press('Escape');
        }
      }
    });
  }
});

for (const width of [1280, 390]) {
  test('shows long names in full (' + width + ' px)', async ({ page }) => {
    const model = 'deepseek-ai/DeepSeek-V4.1-Flash-Instruct';
    const hosts = ['inference-cluster-a.example.org:8001', 'inference-cluster-b.example.org:8001'];
    await page.route('**/api/llm-configs', route => route.fulfill({ json: hosts.map((host, index) => (
      { id: index + 1, name: model, provider: 'vllm', model, endpoint: 'http://' + host + '/v1', is_default: index === 0, has_key: false })) }));
    await page.goto('/');
    await openSettings(page);
    await settings(page).getByRole('button', { name: 'Language models', exact: true }).click();
    await page.setViewportSize({ width, height: 844 });
    const heading = 'Chat-with-PDF LLM';
    const button = trigger(page, heading);
    await expect(button).toHaveText(model + ' · ' + hosts[0]);
    await button.click();
    await expect(menu(page, heading).getByRole('listitem')).toHaveCount(2);
    const cut = await button.locator('xpath=..').evaluate(element => [...element.querySelectorAll('span')]
      .filter(span => span.scrollWidth > span.clientWidth + 1 && getComputedStyle(span).overflowX !== 'visible').map(span => span.textContent));
    expect(cut).toEqual([]);
    for (const host of hosts) await expect(menu(page, heading).getByText(host)).toBeInViewport({ ratio: 1 });
  });
}

for (const colorScheme of ['light', 'dark']) {
  test('an open selector has no axe violations (' + colorScheme + ')', async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await openModels(page);
    const button = trigger(page, 'Extraction LLM');
    await button.focus();
    await page.keyboard.press('Enter');
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('Tab');
    await expect(menu(page, 'Extraction LLM').getByRole('button', { name: 'Edit configuration ds41 (GPU server)' })).toBeFocused();
    const { violations } = await new AxeBuilder({ page }).include('.sv-settings__content').analyze();
    expect(violations.map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }))).toEqual([]);
  });
}
